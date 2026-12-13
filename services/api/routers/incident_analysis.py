"""Incident file analysis — Phase 2: the script's logic behind the API (authenticated).

    POST /api/incidents/analyze          multipart/form-data, field `file` (CSV) → JSON summary
    GET  /api/incidents/results/export   the latest analysis as a downloadable CSV (metric, value, percentage)

Same implementation as scripts/analyze.py: packages/shared/incidents/analysis.py.

Patient data (HIPAA / UK GDPR): the upload is read as a stream and never stored; only the counts
(`to_summary`) are kept, as "the latest analysis" of the department, with who ran it (user id) and
when. No row value — patient_id, description, incident_id — is returned, stored or logged.
"""

from __future__ import annotations

import io
import logging
import os
from datetime import datetime, timezone
from pathlib import PurePath
from typing import Annotated

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import Response
from tinydb import TinyDB

from packages.shared.incidents.analysis import CsvFormatError, analyze_stream, to_csv, to_summary

from ..core.dependencies import CurrentUser
from ..database import get_database

router = APIRouter(prefix="/api/incidents", tags=["incident analysis"])
logger = logging.getLogger("api.incidents.analysis")

TABLE = "incident_analysis"
CSV_TYPES = {"text/csv", "application/csv", "application/vnd.ms-excel", "text/plain", "application/octet-stream", ""}


def max_upload_bytes() -> int:
    try:
        return int(os.environ.get("INCIDENT_ANALYSIS_MAX_MB", "200")) * 1024 * 1024
    except ValueError:
        return 200 * 1024 * 1024


# Same per-request TinyDB dependency as the session check (FastAPI resolves it once per request,
# already holding the database lock), so the store never takes the lock a second time.
Database = Annotated[TinyDB, Depends(get_database)]


def _save_latest(db: TinyDB, record: dict) -> None:
    table = db.table(TABLE)
    table.truncate()
    table.insert(record)


def _latest(db: TinyDB) -> dict | None:
    rows = db.table(TABLE).all()
    return dict(rows[-1]) if rows else None


@router.post("/analyze", responses={
    400: {"description": "Empty file, not UTF-8 text, not CSV or missing required columns"},
    413: {"description": "File too large"},
    415: {"description": "Not a .csv file"},
})
def analyze(db: Database, user: CurrentUser, file: Annotated[UploadFile, File(description="incidents CSV")]):
    name = PurePath(file.filename or "").name
    if not name.lower().endswith(".csv") or (file.content_type or "").split(";")[0].strip().lower() not in CSV_TYPES:
        raise HTTPException(status_code=415, detail="El fichero debe ser un CSV (.csv).")
    size = file.size if file.size is not None else len(file.file.read())
    file.file.seek(0)
    if size == 0:
        raise HTTPException(status_code=400, detail="El fichero está vacío.")
    if size > max_upload_bytes():
        raise HTTPException(status_code=413, detail=f"El fichero supera el máximo de {max_upload_bytes() // (1024 * 1024)} MB.")

    stream = io.TextIOWrapper(file.file, encoding="utf-8-sig", newline="")
    try:
        result = analyze_stream(stream, source=name)
    except CsvFormatError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    finally:
        stream.detach()

    summary = to_summary(result)
    analyzed_at = datetime.now(timezone.utc).isoformat()
    _save_latest(db, {"summary": summary, "analyzed_at": analyzed_at, "analyzed_by": str(user.id)})
    logger.info("incident file analyzed by=%s records=%s valid=%s invalid=%s", user.id, result.total, result.valid,
                result.invalid)
    return {**summary, "analyzed_at": analyzed_at}


@router.get("/results/export", response_class=Response,
            responses={200: {"content": {"text/csv": {}}}, 404: {"description": "No analysis yet"}})
def export_results(db: Database, _user: CurrentUser):
    latest = _latest(db)
    if latest is None:
        raise HTTPException(status_code=404, detail="Todavía no hay ningún análisis: sube primero un fichero CSV.")
    stamp = latest["analyzed_at"][:19].replace(":", "").replace("-", "")
    return Response(
        content=to_csv(latest["summary"]),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="incident-analysis-{stamp}.csv"',
                 "Cache-Control": "no-store"},
    )


@router.get("/results/latest")
def latest_results(db: Database, _user: CurrentUser):
    """The latest analysis as JSON (lets the page show it again after a reload)."""
    latest = _latest(db)
    if latest is None:
        raise HTTPException(status_code=404, detail="Todavía no hay ningún análisis.")
    return {**latest["summary"], "analyzed_at": latest["analyzed_at"]}
