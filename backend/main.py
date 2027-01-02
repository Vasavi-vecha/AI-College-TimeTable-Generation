"""FastAPI application exposing the timetable generation agent.

Endpoints (requirements PDF section 10):
  POST /api/timetable/generate       start a generation job, returns its job id
  GET  /api/timetable/jobs/{id}     job status plus report
  GET  /api/timetable/master        master timetable of the latest version
  GET  /api/timetable/faculty/{id}  faculty view of the latest version
  GET  /api/timetable/section/{id}  section view of the latest version
  GET  /api/timetable/room/{id}     room view of the latest version
  GET  /health                      liveness probe

Solver jobs run in a background task with their own connection so no HTTP
request is held open for the whole search; clients poll the job endpoint,
matching the asynchronous job pattern required by the specification.
"""

import logging
import os
import shutil
import tempfile
import threading
import uuid
import zipfile

import psycopg
from fastapi import FastAPI, HTTPException, UploadFile, File
from fastapi.responses import FileResponse
from fastapi.middleware.cors import CORSMiddleware
from psycopg.types.json import Jsonb

from engine import db_io, dispatcher, validate
from backend.excel_export import export_timetable_xlsx
from backend.dataset_loader import load_uploaded_dataset

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("timetable-agent")

app = FastAPI(title="College Timetable Generation Agent", version="0.2.0")

allowed_origins = [
    origin.strip()
    for origin in os.environ.get(
        "CORS_ORIGINS", "http://localhost:5173,http://localhost:3000,http://localhost:8080"
    ).split(",")
    if origin.strip()
]
app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_credentials=False,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["*"],
)

CSV_OUTPUT = os.environ.get("ENGINE_CSV_OUTPUT", "/app/engine/output/timetable.csv")
XLSX_OUTPUT = os.environ.get("ENGINE_XLSX_OUTPUT", "/app/engine/output/timetable.xlsx")
SUPPORTED_ALGORITHMS = dispatcher.SUPPORTED_ALGORITHMS
DATASET_LOCK = threading.RLock()


def connect():
    return psycopg.connect(db_io.conninfo())


def _has_uploaded_dataset():
    conn = connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT 1 FROM generation_jobs "
                "WHERE params->>'dataset_source' LIKE 'upload-%' "
                "AND status <> 'failed' ORDER BY job_id DESC LIMIT 1"
            )
            return cur.fetchone() is not None
    finally:
        conn.close()


def _has_active_generation():
    conn = connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT 1 FROM generation_jobs "
                "WHERE status IN ('queued', 'running') LIMIT 1"
            )
            return cur.fetchone() is not None
    finally:
        conn.close()


def _solve(ins, algorithm, time_limit=None):
    return dispatcher.solve(ins, algorithm=algorithm, time_limit=time_limit)


def _run_job(job_id: int):
    logger.info("generation job %s starting", job_id)
    conn = None
    try:
        conn = connect()
        with conn.transaction():
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE generation_jobs SET status='running', started_at=coalesce(started_at, now()) "
                    "WHERE job_id=%s",
                    (job_id,),
                )

        with conn.cursor() as cur:
            cur.execute("SELECT params->>'algorithm' FROM generation_jobs WHERE job_id=%s", (job_id,))
            algorithm = cur.fetchone()[0] or "cp-sat"
        ins = db_io.load_inputs(conn)
        conn.commit()

        entries, stats = _solve(ins, algorithm)
        violations = validate.validate(ins, entries)
        diagnostics = {
            "algorithm": algorithm,
            "sessions": stats["sessions"],
            "entries_placed": stats["entries"],
            "attempts": stats["attempts"],
            "backtracks": stats["backtracks"],
            "forward_checks": stats.get("forward_checks", 0),
            "nodes": stats.get("nodes", 0),
            "search_result": stats["result"],
        }
        path = None
        if entries and not violations:
            path = db_io.emit_csv(entries, CSV_OUTPUT)
        db_io.write_results(conn, entries, stats["runtime_seconds"], violations, diagnostics,
                            algorithm=algorithm, job_id=job_id, csv_path=path)
        logger.info("generation job %s finished: entries=%s violations=%s csv=%s",
                    job_id, len(entries), len(violations), path)
    except Exception:
        logger.exception("generation job %s failed", job_id)
        try:
            if conn is None:
                conn = connect()
            with conn.transaction():
                with conn.cursor() as cur:
                    cur.execute("UPDATE generation_jobs SET status='failed', finished_at=now() WHERE job_id=%s",
                                (job_id,))
                    cur.execute("INSERT INTO generation_reports (job_id, diagnostics) VALUES (%s, %s)",
                                (job_id, Jsonb({"error": "see backend logs"})))
        except Exception:
            logger.exception("could not mark job %s as failed", job_id)
    finally:
        if conn is not None:
            conn.close()


@app.get("/health")
def health():
    return {"status": "ok", "service": "timetable-generation-agent"}


@app.post("/api/timetable/generate")
def generate(algorithm: str | None = None):
    algorithm = (algorithm or dispatcher.default_algorithm()).lower().strip()
    if algorithm not in SUPPORTED_ALGORITHMS:
        raise HTTPException(status_code=400, detail="only cp-sat is supported")
    if not _has_uploaded_dataset():
        raise HTTPException(status_code=409, detail="upload a dataset before generating a timetable")

    with DATASET_LOCK:
        if _has_active_generation():
            raise HTTPException(status_code=409, detail="another timetable generation job is already running")
        conn = connect()
        try:
            with conn.transaction():
                with conn.cursor() as cur:
                    cur.execute(
                        "INSERT INTO generation_jobs (status, params) VALUES ('queued', %s) RETURNING job_id",
                        (Jsonb({"algorithm": algorithm}),),
                    )
                    job_id = cur.fetchone()[0]
        finally:
            conn.close()

    threading.Thread(target=_run_job, args=(job_id,), daemon=True,
                     name=f"generation-job-{job_id}").start()
    return {"job_id": job_id, "status": "queued", "algorithm": algorithm}


@app.get("/api/timetable/jobs/{job_id}")
def job_status(job_id: int):
    conn = connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT j.status, j.started_at, j.finished_at, r.objective_score, "
                "       r.violations, r.diagnostics, r.runtime_seconds "
                "FROM generation_jobs j LEFT JOIN generation_reports r ON r.job_id = j.job_id "
                "WHERE j.job_id = %s", (job_id,),
            )
            row = cur.fetchone()
    finally:
        conn.close()
    if row is None:
        raise HTTPException(status_code=404, detail=f"job {job_id} not found")
    return {"job_id": job_id, "status": row[0], "started_at": row[1], "finished_at": row[2],
            "objective_score": row[3], "violations": row[4], "diagnostics": row[5],
            "runtime_seconds": row[6]}


def _version_filter(version_id):
    if version_id is None:
        return "(SELECT max(version_id) FROM timetable_versions)"
    return str(int(version_id))


ENTRY_SELECT = (
    "SELECT e.entry_id, e.day, e.start_period, e.end_period, e.session_type, "
    "       ps.start_time AS start_time, pe.end_time AS end_time, "
    "       e.section_id, e.subject_id, s.section_label, sub.subject_name, "
    "       sub.subject_code, sub.subject_acronym, sub.subject_sub_acronym, "
    "       f.name AS faculty_name, r.room_name "
    "FROM timetable_entries e "
    "JOIN sections s   ON s.section_id   = e.section_id "
    "JOIN subjects sub ON sub.subject_id = e.subject_id "
    "JOIN faculty f    ON f.faculty_id   = e.faculty_id "
    "JOIN rooms r      ON r.room_id       = e.room_id "
    "JOIN periods ps   ON ps.day = e.day AND ps.period_number = e.start_period "
    "JOIN periods pe   ON pe.day = e.day AND pe.period_number = e.end_period "
    "WHERE e.version_id = {v} {{extra}} ORDER BY e.day, e.start_period, e.entry_id"
)


def _entries(extra_sql="", extra_params=(), version_id=None):
    if not _has_uploaded_dataset():
        raise HTTPException(status_code=409, detail="upload a dataset before viewing timetable results")
    sql = ENTRY_SELECT.format(v=_version_filter(version_id)).replace("{extra}", extra_sql)
    conn = connect()
    try:
        with conn.cursor() as cur:
            cur.execute(sql, extra_params)
            cols = [d.name for d in cur.description]
            return [dict(zip(cols, row)) for row in cur.fetchall()]
    finally:
        conn.close()


@app.get("/api/timetable/master")
def master(version_id: int | None = None):
    return {"entries": _entries(version_id=version_id)}


@app.get("/api/timetable/faculty/{faculty_id}")
def faculty_view(faculty_id: int, version_id: int | None = None):
    return {"faculty_id": faculty_id,
            "entries": _entries(extra_sql="AND e.faculty_id = %s", extra_params=(faculty_id,), version_id=version_id)}


@app.get("/api/timetable/section/{section_id}")
def section_view(section_id: int, version_id: int | None = None):
    return {"section_id": section_id,
            "entries": _entries(extra_sql="AND e.section_id = %s", extra_params=(section_id,), version_id=version_id)}


@app.get("/api/timetable/room/{room_id}")
def room_view(room_id: int, version_id: int | None = None):
    return {"room_id": room_id,
            "entries": _entries(extra_sql="AND e.room_id = %s", extra_params=(room_id,), version_id=version_id)}


@app.get("/api/timetable/export/excel")
def export_excel(version_id: int | None = None, section_id: int | None = None):
    """Download the formatted timetable workbook.

    The workbook contains only configurable timetable layout, acronym fields,
    and subject catalog formatting; institution-specific document metadata is
    intentionally excluded.
    """
    extra_sql = ""
    extra_params = ()
    if section_id is not None:
        extra_sql = "AND e.section_id = %s"
        extra_params = (int(section_id),)
    entries = _entries(extra_sql=extra_sql, extra_params=extra_params, version_id=version_id)
    conn = connect()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT day, period_number, start_time, end_time FROM periods ORDER BY period_id")
            periods = [dict(zip(("day", "period_number", "start_time", "end_time"), row))
                       for row in cur.fetchall()]
    finally:
        conn.close()
    path = export_timetable_xlsx(entries, periods, XLSX_OUTPUT)
    return FileResponse(path, filename="timetable.xlsx",
                        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


def _run_upload_job(job_id: int, zip_path: str, record_source: str, dataset_name: str, temp_root: str):
    """Load an uploaded snapshot and solve it without holding the HTTP request."""
    conn = None
    try:
        extract_root = os.path.join(temp_root, "extracted")
        os.makedirs(extract_root, exist_ok=True)
        with zipfile.ZipFile(zip_path, "r") as archive:
            for member in archive.infolist():
                normalized = os.path.normpath(member.filename).replace("\\", "/")
                if normalized.startswith("../") or normalized.startswith("/"):
                    raise ValueError("ZIP contains an unsafe path")
                archive.extract(member, extract_root)

        conn = connect()
        with conn.transaction():
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE generation_jobs SET status='running', started_at=coalesce(started_at, now()) "
                    "WHERE job_id=%s", (job_id,),
                )

        with DATASET_LOCK:
            counts = load_uploaded_dataset(conn, extract_root, record_source)
            ins = db_io.load_inputs(conn)
            conn.commit()

            algorithm = dispatcher.default_algorithm()
            entries, stats = _solve(ins, algorithm)
            violations = validate.validate(ins, entries)
            diagnostics = {
                "algorithm": algorithm,
                "dataset_source": record_source,
                "dataset_name": dataset_name,
                "uploaded_row_counts": counts,
                "sessions": stats["sessions"],
                "entries_placed": stats["entries"],
                "attempts": stats["attempts"],
                "backtracks": stats["backtracks"],
                "nodes": stats.get("nodes", 0),
                "search_result": stats["result"],
            }
            csv_path = None
            if entries and not violations:
                csv_path = db_io.emit_csv(
                    entries,
                    os.path.join(os.path.dirname(CSV_OUTPUT), f"timetable_{record_source}.csv"),
                )

            result = db_io.write_results(
                conn,
                entries,
                stats["runtime_seconds"],
                violations,
                diagnostics,
                algorithm=algorithm,
                job_id=job_id,
                csv_path=csv_path,
            )
            with conn.transaction():
                with conn.cursor() as cur:
                    cur.execute(
                        "UPDATE generation_reports SET diagnostics = diagnostics || %s WHERE job_id=%s",
                        (Jsonb({"version_id": result["version_id"], "csv_path": csv_path}), job_id),
                    )
        logger.info("upload job %s finished: entries=%s violations=%s", job_id, len(entries), len(violations))
    except Exception as exc:
        logger.exception("upload job %s failed", job_id)
        try:
            if conn is None:
                conn = connect()
            with conn.transaction():
                with conn.cursor() as cur:
                    cur.execute("UPDATE generation_jobs SET status='failed', finished_at=now() WHERE job_id=%s", (job_id,))
                    cur.execute(
                        "INSERT INTO generation_reports (job_id, diagnostics) VALUES (%s, %s)",
                        (job_id, Jsonb({"dataset_name": dataset_name, "error": str(exc)})),
                    )
        except Exception:
            logger.exception("could not mark upload job %s as failed", job_id)
    finally:
        if conn is not None:
            conn.close()
        shutil.rmtree(temp_root, ignore_errors=True)


@app.post("/api/timetable/datasets/upload")
def upload_dataset(file: UploadFile = File(...)):
    """Queue a ZIP dataset for automatic loading and timetable generation."""
    if not file.filename or not file.filename.lower().endswith(".zip"):
        raise HTTPException(status_code=400, detail="upload must be a ZIP file")

    upload_id = uuid.uuid4().hex[:12]
    record_source = f"upload-{upload_id}"
    temp_root = tempfile.mkdtemp(prefix="timetable-upload-")
    zip_path = os.path.join(temp_root, "dataset.zip")

    try:
        with open(zip_path, "wb") as output:
            shutil.copyfileobj(file.file, output, length=1024 * 1024)

        with DATASET_LOCK:
            if _has_active_generation():
                raise HTTPException(status_code=409, detail="another timetable generation job is already running")
            conn = connect()
            try:
                with conn.transaction():
                    with conn.cursor() as cur:
                        cur.execute(
                            "INSERT INTO generation_jobs (status, params) VALUES ('queued', %s) RETURNING job_id",
                            (Jsonb({
                                "algorithm": dispatcher.default_algorithm(),
                                "dataset_source": record_source,
                                "dataset_name": file.filename,
                            }),),
                        )
                        job_id = cur.fetchone()[0]
            finally:
                conn.close()

        threading.Thread(
            target=_run_upload_job,
            args=(job_id, zip_path, record_source, file.filename, temp_root),
            daemon=True,
            name=f"dataset-upload-job-{job_id}",
        ).start()
        return {
            "job_id": job_id,
            "status": "queued",
            "dataset_source": record_source,
            "dataset_name": file.filename,
        }
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except zipfile.BadZipFile:
        raise HTTPException(status_code=400, detail="invalid or corrupted ZIP file")
    except Exception:
        shutil.rmtree(temp_root, ignore_errors=True)
        raise
