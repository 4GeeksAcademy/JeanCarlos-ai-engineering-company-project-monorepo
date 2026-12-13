"""Incident file analyzer: the BRIEFING's expected values, in the script and in the API (same logic).

Test data is synthetic: the BRIEFING's sample file plus hand-made rows with fake identifiers.
"""

import csv
import io
import re
import subprocess
import sys
from pathlib import Path

import pytest

from packages.shared.incidents.analysis import CsvFormatError, analyze_file, analyze_stream, to_csv, to_summary

ROOT = Path(__file__).resolve().parents[3]
SAMPLE = ROOT / "scripts" / "incidents-healthcore.csv"
HEADER = "incident_id,date,clinic_id,country,category,description,status,patient_id,satisfaction_score\n"
PATIENT = re.compile(r"PAT-\d+")

EXPECTED = {
    "totals": {"records": 100, "valid": 94, "invalid": 6},
    "invalid_by_rule": {"invalid_clinic_id": 1, "country_mismatch": 1, "invalid_category": 1, "empty_description": 1,
                        "missing_patient_id": 1, "closed_without_score": 1, "score_out_of_range": 0},
    "by_category": {"APPOINTMENT": (30, 31.9), "BILLING": (20, 21.3), "CLINICAL_CARE": (14, 14.9),
                    "ACCESSIBILITY": (17, 18.1), "ADMINISTRATIVE": (13, 13.8)},
    "by_status": {"OPEN": (28, 29.8), "CLOSED": (52, 55.3), "DISCARDED": (14, 14.9)},
    "by_country": {"US": (61, 64.9), "UK": (33, 35.1)},
    "scores": {1: 3, 2: 5, 3: 12, 4: 23, 5: 9},
}


def check_expected(summary: dict) -> None:
    assert summary["totals"] == EXPECTED["totals"]
    assert {i["rule"]: i["count"] for i in summary["invalid_by_rule"]} == EXPECTED["invalid_by_rule"]
    for section in ("by_category", "by_status", "by_country"):
        assert {i["value"]: (i["count"], i["percentage"]) for i in summary[section]} == EXPECTED[section]
    satisfaction = summary["satisfaction"]
    assert (satisfaction["closed_cases"], satisfaction["scored_cases"], satisfaction["average"]) == (52, 52, 3.58)
    assert {i["score"]: i["count"] for i in satisfaction["distribution"]} == EXPECTED["scores"]


def rows_csv(*rows: str) -> str:
    return HEADER + "".join(row + "\n" for row in rows)


GOOD = "HC-000001,2024-01-13,US-FL-01,US,ACCESSIBILITY,Wheelchair ramp blocked,CLOSED,PAT-000000,4"


# ================================================================ shared logic (script == API)


def test_the_sample_file_gives_exactly_the_briefing_values():
    check_expected(to_summary(analyze_file(SAMPLE)))


def test_the_sample_in_scripts_is_the_briefing_file():
    assert SAMPLE.read_bytes() == (ROOT / "data" / "raw" / "incidents-healthcore.csv").read_bytes()


@pytest.mark.parametrize("row, rule", [
    ("HC-000002,2024-01-13,US-XX-09,US,BILLING,Unexpected charge,OPEN,PAT-000000,", "invalid_clinic_id"),
    ("HC-000002,2024-01-13,UK-MAN-01,US,BILLING,Unexpected charge,OPEN,PAT-000000,", "country_mismatch"),
    ("HC-000002,2024-01-13,US-TX-01,US,PARKING,Unexpected charge,OPEN,PAT-000000,", "invalid_category"),
    ("HC-000002,2024-01-13,US-TX-01,US,BILLING,abc,OPEN,PAT-000000,", "empty_description"),
    ("HC-000002,2024-01-13,US-TX-01,US,BILLING,Unexpected charge,OPEN,000000,", "missing_patient_id"),
    ("HC-000002,2024-01-13,US-TX-01,US,BILLING,Unexpected charge,CLOSED,PAT-000000,", "closed_without_score"),
    ("HC-000002,2024-01-13,US-TX-01,US,BILLING,Unexpected charge,OPEN,PAT-000000,7", "score_out_of_range"),
    ("HC-000002,2024-01-13,US-TX-01,US,BILLING,Unexpected charge,CLOSED,PAT-000000,4.5", "score_out_of_range"),
    ("HC-000002,2024-01-13,US-TX-01,US,BILLING,Unexpected charge,PENDING,PAT-000000,", "invalid_status"),
    ("HC-000002,13/01/2024,US-TX-01,US,BILLING,Unexpected charge,OPEN,PAT-000000,", "invalid_date"),
    ("X-1,2024-01-13,US-TX-01,US,BILLING,Unexpected charge,OPEN,PAT-000000,", "invalid_incident_id"),
    ("HC-000002,2024-01-13,US-TX-01,US,BILLING,Unexpected charge,OPEN,PAT-000000,,extra", "malformed_row"),
])
def test_each_rule_is_detected_counted_and_never_silently_ignored(row, rule):
    summary = to_summary(analyze_stream(io.StringIO(rows_csv(GOOD, row))))
    assert summary["totals"] == {"records": 2, "valid": 1, "invalid": 1}
    assert {i["rule"]: i["count"] for i in summary["invalid_by_rule"]}[rule] == 1


def test_an_open_case_may_have_a_score_and_the_average_uses_closed_cases_only():
    summary = to_summary(analyze_stream(io.StringIO(rows_csv(
        GOOD, "HC-000002,2024-01-14,UK-LON-01,UK,BILLING,Unexpected charge,OPEN,PAT-000000,1"))))
    assert summary["totals"]["valid"] == 2 and summary["satisfaction"]["average"] == 4.0


@pytest.mark.parametrize("content, message", [
    ("", "vacío"),
    (HEADER, "solo tiene la cabecera"),
    ("incident_id,date,status\nHC-000001,2024-01-13,OPEN\n", "Faltan columnas"),
])
def test_unusable_files_are_rejected_with_a_clear_message(content, message):
    with pytest.raises(CsvFormatError, match=message):
        analyze_stream(io.StringIO(content))


def test_a_utf8_bom_and_spaces_in_the_header_are_accepted():
    header = "﻿" + ", ".join(HEADER.strip().split(",")) + "\n"
    assert to_summary(analyze_stream(io.StringIO(header + GOOD + "\n")))["totals"]["valid"] == 1


def test_a_large_file_is_streamed():
    body = io.StringIO(HEADER + (GOOD + "\n") * 50_000)
    assert to_summary(analyze_stream(body))["totals"] == {"records": 50_000, "valid": 50_000, "invalid": 0}


def test_the_export_has_one_row_per_metric_and_no_patient_data():
    text = to_csv(to_summary(analyze_file(SAMPLE)))
    rows = list(csv.reader(io.StringIO(text)))
    assert rows[0] == ["metric", "value", "percentage"]
    metrics = {r[0]: r[1:] for r in rows[1:]}
    assert metrics["valid_records"] == ["94", ""] and metrics["category.ACCESSIBILITY"] == ["17", "18.1"]
    assert metrics["satisfaction.average"] == ["3.58", ""] and len(metrics) == len(rows) - 1
    assert not PATIENT.search(text)


# ================================================================ script (Phase 1)


def run_script(*args, stdin="n\n", cwd):
    return subprocess.run([sys.executable, str(ROOT / "scripts" / "analyze.py"), *args], input=stdin,
                          capture_output=True, text=True, cwd=cwd)


def test_the_script_prints_the_report_and_exports_on_yes(tmp_path):
    run = run_script(str(SAMPLE), stdin="s\n", cwd=tmp_path)
    assert run.returncode == 0
    for expected in ("TOTAL RECORDS IN FILE", "Missing patient_id", "Closed case, no score", "ACCESSIBILITY",
                     "Scored cases: 52 of 52", "Average score: 3.58", "(31.9%)", "[s / n]"):
        assert expected in run.stdout
    assert re.search(r"Valid records \.+\s+94", run.stdout) and re.search(r"Invalid records \.+\s+6", run.stdout)
    assert (tmp_path / "results.csv").read_text() == to_csv(to_summary(analyze_file(SAMPLE)))
    assert not PATIENT.search(run.stdout + run.stderr)


def test_the_script_does_not_export_on_no(tmp_path):
    assert run_script(str(SAMPLE), stdin="n\n", cwd=tmp_path).returncode == 0
    assert not (tmp_path / "results.csv").exists()


def test_the_script_reports_a_missing_or_unusable_file(tmp_path):
    assert run_script("missing.csv", cwd=tmp_path).returncode == 2
    (tmp_path / "empty.csv").write_text("")
    run = run_script("empty.csv", cwd=tmp_path)
    assert run.returncode == 1 and "vacío" in run.stderr


# ================================================================ API (Phase 2)


@pytest.fixture
def headers(user_factory, auth_headers):
    return auth_headers(user_factory(username="patient.experience"))


def upload(client, headers, content: bytes, name="incidents-healthcore.csv", content_type="text/csv"):
    return client.post("/api/incidents/analyze", files={"file": (name, content, content_type)}, headers=headers)


def test_the_api_returns_the_same_summary_as_the_script(client, headers):
    response = upload(client, headers, SAMPLE.read_bytes())
    assert response.status_code == 200
    body = response.json()
    check_expected(body)
    assert body["source_file"] == "incidents-healthcore.csv" and body["analyzed_at"]
    assert not PATIENT.search(response.text)


def test_the_export_downloads_the_latest_analysis(client, headers):
    assert client.get("/api/incidents/results/export", headers=headers).status_code == 404
    upload(client, headers, SAMPLE.read_bytes())
    response = client.get("/api/incidents/results/export", headers=headers)
    assert response.status_code == 200 and response.headers["content-type"].startswith("text/csv")
    assert response.headers["content-disposition"].startswith('attachment; filename="incident-analysis-')
    assert response.text == to_csv(to_summary(analyze_file(SAMPLE)))
    upload(client, headers, rows_csv(GOOD).encode())  # a newer analysis replaces it
    assert "total_records,1," in client.get("/api/incidents/results/export", headers=headers).text
    assert client.get("/api/incidents/results/latest", headers=headers).json()["totals"]["records"] == 1


def test_nothing_of_the_file_is_stored_only_counts(client, headers, database):
    upload(client, headers, SAMPLE.read_bytes())
    stored = str(database.table("incident_analysis").all())
    assert not PATIENT.search(stored) and "HC-0000" not in stored and "Wheelchair" not in stored


@pytest.mark.parametrize("content, name, content_type, status, message", [
    (b"", "incidents.csv", "text/csv", 400, "vacío"),
    (HEADER.encode(), "incidents.csv", "text/csv", 400, "cabecera"),
    (b"a,b\n1,2\n", "incidents.csv", "text/csv", 400, "Faltan columnas"),
    (b"\xff\xfe\x00\x01binary", "incidents.csv", "text/csv", 400, "UTF-8"),
    (b"%PDF-1.7", "incidents.pdf", "application/pdf", 415, "CSV"),
    (HEADER.encode(), "incidents.csv", "application/pdf", 415, "CSV"),
])
def test_bad_input_gets_an_appropriate_status_and_message(client, headers, content, name, content_type, status, message):
    response = upload(client, headers, content, name, content_type)
    assert response.status_code == status and message in response.json()["detail"]


def test_a_file_over_the_limit_is_refused(client, headers, monkeypatch):
    monkeypatch.setenv("INCIDENT_ANALYSIS_MAX_MB", "0")
    assert upload(client, headers, SAMPLE.read_bytes()).status_code == 413


def test_a_missing_file_field_is_a_400(client, headers):
    assert client.post("/api/incidents/analyze", headers=headers).status_code == 400


def test_the_endpoints_require_a_session(client):
    assert client.post("/api/incidents/analyze", files={"file": ("a.csv", SAMPLE.read_bytes(), "text/csv")}).status_code == 401
    assert client.get("/api/incidents/results/export").status_code == 401
