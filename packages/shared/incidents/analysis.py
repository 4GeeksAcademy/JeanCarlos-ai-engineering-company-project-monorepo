"""Incident file analysis (BRIEFING «Procesador de Reportes de Incidentes»).

One implementation, used without duplication by:
- scripts/analyze.py                         — console report + results.csv
- services/api/routers/incident_analysis.py  — POST /api/incidents/analyze, GET /api/incidents/results/export

Validation is `csv_row_errors` (validation.py), the same rules the incident manager's CSV seed uses.

Zero patient exposure (HIPAA / UK GDPR): `patient_id` is only checked for presence and format.
No value of any row — patient_id, description, incident_id — ever reaches the result: an
`Analysis` holds counts only, so the console report, the JSON summary and the CSV export cannot leak
a record. Invalid records are reported by rule ("Missing patient_id: 1"), never by value.

The file is read as a stream (one row at a time), so a production export of a million rows needs
memory for the counters only.
"""

from __future__ import annotations

import csv
import io
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO

from .validation import CSV_RULES, csv_row_errors

REQUIRED_COLUMNS = (
    "incident_id", "date", "clinic_id", "country", "category",
    "description", "status", "patient_id", "satisfaction_score",
)
CATEGORIES = ("APPOINTMENT", "BILLING", "CLINICAL_CARE", "ACCESSIBILITY", "ADMINISTRATIVE")
STATUSES = ("OPEN", "CLOSED", "DISCARDED")
COUNTRIES = ("US", "UK")
SCORE_LABELS = {1: "Very dissatisfied", 2: "Dissatisfied", 3: "Neutral", 4: "Satisfied", 5: "Very satisfied"}

# The rules of the BRIEFING's table, always reported (even at 0), in its order.
BRIEFING_RULES = (
    "invalid_clinic_id", "country_mismatch", "invalid_category", "empty_description",
    "missing_patient_id", "closed_without_score", "score_out_of_range",
)
# Required-field checks that are not in that table: reported only when they fire.
RULE_LABELS = {**CSV_RULES, "malformed_row": "Malformed row (wrong number of columns)"}
RULE_ORDER = BRIEFING_RULES + tuple(code for code in RULE_LABELS if code not in BRIEFING_RULES)


class CsvFormatError(ValueError):
    """The file cannot be analysed (empty, not UTF-8 text, not CSV or missing columns)."""


@dataclass
class Analysis:
    source: str
    total: int = 0
    valid: int = 0
    invalid: int = 0
    invalid_by_rule: Counter = field(default_factory=Counter)  # records that broke each rule
    by_category: Counter = field(default_factory=Counter)
    by_status: Counter = field(default_factory=Counter)
    by_country: Counter = field(default_factory=Counter)
    closed: int = 0
    scores: Counter = field(default_factory=Counter)  # closed cases with a score: score -> count

    @property
    def scored(self) -> int:
        return sum(self.scores.values())

    @property
    def average(self) -> float | None:
        if not self.scored:
            return None
        return round(sum(score * count for score, count in self.scores.items()) / self.scored, 2)

    def pct(self, count: int) -> float:
        return round(count * 100 / self.valid, 1) if self.valid else 0.0

    def rules(self) -> list[tuple[str, str, int]]:
        """(code, label, records) — the BRIEFING's rules always, the others only when they fired."""
        return [(code, RULE_LABELS[code], self.invalid_by_rule[code]) for code in RULE_ORDER
                if code in BRIEFING_RULES or self.invalid_by_rule[code]]


def analyze_rows(rows: Iterable[Mapping[str, object]], source: str = "") -> Analysis:
    result = Analysis(source=source)
    for row in rows:
        result.total += 1
        errors = csv_row_errors(row)
        if None in row or any(value is None for value in row.values()):  # extra or missing columns
            errors.append("malformed_row")
        if errors:
            result.invalid += 1
            result.invalid_by_rule.update(set(errors))
            continue
        result.valid += 1
        status = row["status"].strip()
        result.by_category[row["category"].strip()] += 1
        result.by_status[status] += 1
        result.by_country[row["country"].strip()] += 1
        if status == "CLOSED":
            result.closed += 1
            result.scores[int(row["satisfaction_score"].strip())] += 1  # validated: 1–5, required if CLOSED
    return result


def analyze_stream(stream: IO[str], source: str = "") -> Analysis:
    """Validate the header, then analyse row by row."""
    try:
        reader = csv.DictReader(stream)
        header = reader.fieldnames
    except (UnicodeDecodeError, csv.Error) as error:
        raise CsvFormatError("El fichero no es un CSV de texto UTF-8 válido.") from error
    if not header:
        raise CsvFormatError("El fichero está vacío.")
    reader.fieldnames = [name.strip().lstrip("﻿") for name in header]
    missing = [name for name in REQUIRED_COLUMNS if name not in reader.fieldnames]
    if missing:
        raise CsvFormatError(f"Faltan columnas obligatorias en la cabecera: {', '.join(missing)}.")
    try:
        result = analyze_rows(reader, source)
    except (UnicodeDecodeError, csv.Error) as error:
        raise CsvFormatError("El fichero no es un CSV de texto UTF-8 válido.") from error
    if result.total == 0:
        raise CsvFormatError("El fichero solo tiene la cabecera: no contiene registros.")
    return result


def analyze_file(path: str | Path) -> Analysis:
    path = Path(path)
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return analyze_stream(stream, source=path.name)


# ---------------------------------------------------------------- outputs (counts only)


def to_summary(result: Analysis) -> dict:
    """JSON summary returned by the API."""
    def breakdown(counts: Counter, keys: tuple) -> list[dict]:
        return [{"value": key, "count": counts[key], "percentage": result.pct(counts[key])} for key in keys]

    return {
        "source_file": result.source,
        "totals": {"records": result.total, "valid": result.valid, "invalid": result.invalid},
        "invalid_by_rule": [{"rule": code, "label": label, "count": count} for code, label, count in result.rules()],
        "by_category": breakdown(result.by_category, CATEGORIES),
        "by_status": breakdown(result.by_status, STATUSES),
        "by_country": breakdown(result.by_country, COUNTRIES),
        "satisfaction": {
            "closed_cases": result.closed,
            "scored_cases": result.scored,
            "average": result.average,
            "distribution": [{"score": score, "label": SCORE_LABELS[score], "count": result.scores[score]}
                             for score in SCORE_LABELS],
        },
    }


def metric_rows(summary: Mapping) -> list[tuple[str, object, object]]:
    """One row per metric: (metric, value, percentage) — the export format of the BRIEFING (James Osei)."""
    totals = summary["totals"]
    rows: list[tuple[str, object, object]] = [
        ("total_records", totals["records"], ""),
        ("valid_records", totals["valid"], ""),
        ("invalid_records", totals["invalid"], ""),
    ]
    rows += [(f"invalid.{item['rule']}", item["count"], "") for item in summary["invalid_by_rule"]]
    for section, prefix in (("by_category", "category"), ("by_status", "status"), ("by_country", "country")):
        rows += [(f"{prefix}.{item['value']}", item["count"], item["percentage"]) for item in summary[section]]
    satisfaction = summary["satisfaction"]
    rows += [
        ("satisfaction.closed_cases", satisfaction["closed_cases"], ""),
        ("satisfaction.scored_cases", satisfaction["scored_cases"], ""),
        ("satisfaction.average", "" if satisfaction["average"] is None else f"{satisfaction['average']:.2f}", ""),
    ]
    rows += [(f"satisfaction.score_{item['score']}", item["count"], "") for item in satisfaction["distribution"]]
    return rows


def to_csv(summary: Mapping) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(("metric", "value", "percentage"))
    writer.writerows(metric_rows(summary))
    return buffer.getvalue()


def _line(branch: str, label: str, value: object, suffix: str = "", width: int = 36) -> str:
    dots = "." * max(2, width - len(label) - 1)
    return f"  {branch} {label} {dots} {value:>3}{suffix}"


def render_report(result: Analysis) -> str:
    """Console report, in the layout of the BRIEFING's «Salida esperada»."""
    rule = "=" * 60

    def tree(items: list[tuple[str, object, str]]) -> list[str]:
        return [_line("└─" if i == len(items) - 1 else "├─", label, value, suffix)
                for i, (label, value, suffix) in enumerate(items)]

    def shares(counts: Counter, keys: tuple) -> list[tuple[str, object, str]]:
        return [(key, counts[key], f"  ({result.pct(counts[key]):.1f}%)") for key in keys]

    lines = [rule, "  HEALTHCORE — PATIENT INCIDENT REPORT ANALYSIS", f"  Source file: {result.source}", rule, "",
             f"TOTAL RECORDS IN FILE {'.' * 16} {result.total:>3}",
             *tree([("Valid records", result.valid, ""), ("Invalid records", result.invalid, "")]), "",
             "INVALID RECORDS BREAKDOWN",
             *tree([(label, count, "") for _code, label, count in result.rules()]),
             "  (a record that breaks several rules counts once in each; patient data is never shown)", "",
             "BREAKDOWN BY CATEGORY (valid records)", *tree(shares(result.by_category, CATEGORIES)), "",
             "BREAKDOWN BY STATUS (valid records)", *tree(shares(result.by_status, STATUSES)), "",
             "BREAKDOWN BY COUNTRY (valid records)", *tree(shares(result.by_country, COUNTRIES)), "",
             "SATISFACTION INDEX (closed cases)",
             f"  Scored cases: {result.scored} of {result.closed}",
             f"  Average score: {'—' if result.average is None else f'{result.average:.2f}'} / 5",
             *tree([(f"Score {score} ({label})", result.scores[score], "") for score, label in SCORE_LABELS.items()]),
             "", rule]
    return "\n".join(lines)
