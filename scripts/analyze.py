"""HealthCore incident file analyzer — Phase 1 (console).

    python analyze.py incidents-healthcore.csv
    python analyze.py incidents-healthcore.csv --export s        # no prompt (automation)

Validates every record with the BRIEFING's rules, prints the summary and asks whether to export
it to results.csv (one row per metric: metric, value, percentage).

The logic lives in packages/shared/incidents/analysis.py and is the same one the API runs
(POST /api/incidents/analyze). Only the standard library is needed. Patient identifiers are never
printed, logged or exported (HIPAA / UK GDPR): the report shows counts per rule only.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # repository root: packages.shared

from packages.shared.incidents.analysis import (  # noqa: E402
    CsvFormatError, analyze_file, render_report, to_csv, to_summary,
)

YES = {"s", "si", "sí", "y", "yes"}
NO = {"n", "no"}


def ask_export() -> bool:
    while True:
        try:
            answer = input("¿Deseas exportar los resultados a CSV? [s / n]: ").strip().lower()
        except EOFError:  # no terminal (piped run): do not export
            print()
            return False
        if answer in YES:
            return True
        if answer in NO:
            return False
        print("Responde «s» o «n».")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Analiza el fichero CSV de incidencias de HealthCore.")
    parser.add_argument("csv_path", help="ruta al fichero CSV (p. ej. incidents-healthcore.csv)")
    parser.add_argument("--output", default="results.csv", help="fichero de exportación (por defecto: results.csv)")
    parser.add_argument("--export", choices=sorted(YES | NO), help="responde a la pregunta de exportación sin preguntar")
    args = parser.parse_args(argv)

    path = Path(args.csv_path)
    if not path.is_file():
        print(f"Error: no existe el fichero «{path}».", file=sys.stderr)
        return 2
    try:
        result = analyze_file(path)
    except CsvFormatError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1

    print(render_report(result))
    export = args.export.lower() in YES if args.export else ask_export()
    if export:
        output = Path(args.output)
        output.write_text(to_csv(to_summary(result)), encoding="utf-8")
        print(f"Resultados exportados a {output} (una fila por métrica, sin datos de pacientes).")
    else:
        print("No se exportó ningún fichero.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
