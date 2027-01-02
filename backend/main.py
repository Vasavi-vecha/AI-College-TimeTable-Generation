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
import threading

import psycopg
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.middleware.cors import CORSMiddleware
from psycopg.types.json import Jsonb

from engine import db_io, solver, validate
from backend.excel_export import export_timetable_xlsx

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("timetable-agent")

app = FastAPI(title="College Timetable Generation Agent", version="0.1.0")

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

CSV_OUTPUT = os.environ.get("ENGINE_CSV_OUTPUT", "/app/engine/output/brute_force_timetable.csv")
XLSX_OUTPUT = os.environ.get("ENGINE_XLSX_OUTPUT", "/app/engine/output/timetable.xlsx")


def connect():
    return psycopg.connect(db_io.conninfo())


def _run_job(job_id: int):
    logger.info("generation job %s starting", job_id)
    conn = None
    try:
        conn = connect()
        ins = db_io.load_inputs(conn)
        conn.commit()

        entries, stats = solver.solve(ins)
        violations = validate.validate(ins, entries)
        diagnostics = {
            "algorithm": "brute-force",
            "sessions": stats["sessions"],
            "entries_placed": stats["entries"],
            "attempts": stats["attempts"],
            "backtracks": stats["backtracks"],
            "search_result": stats["result"],
        }
        path = None
        if entries and not violations:
            path = db_io.emit_csv(entries, CSV_OUTPUT)
        db_io.write_results(conn, entries, stats["runtime_seconds"], violations, diagnostics,
                            algorithm="brute-force", job_id=job_id, csv_path=path)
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
def generate(algorithm: str = "brute-force"):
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
    "       e.section_id, e.subject_id, s.section_label, sub.subject_name, "
    "       sub.subject_code, sub.subject_acronym, sub.subject_sub_acronym, "
    "       f.name AS faculty_name, r.room_name "
    "FROM timetable_entries e "
    "JOIN sections s   ON s.section_id   = e.section_id "
    "JOIN subjects sub ON sub.subject_id = e.subject_id "
    "JOIN faculty f    ON f.faculty_id   = e.faculty_id "
    "JOIN rooms r      ON r.room_id       = e.room_id "
    "WHERE e.version_id = {v} {{extra}} ORDER BY e.day, e.start_period, e.entry_id"
)


def _entries(extra="", version_id=None):
    sql = ENTRY_SELECT.format(v=_version_filter(version_id)).format(extra=extra)
    conn = connect()
    try:
        with conn.cursor() as cur:
            cur.execute(sql)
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
            "entries": _entries(extra="AND e.faculty_id = %d" % faculty_id, version_id=version_id)}


@app.get("/api/timetable/section/{section_id}")
def section_view(section_id: int, version_id: int | None = None):
    return {"section_id": section_id,
            "entries": _entries(extra="AND e.section_id = %d" % section_id, version_id=version_id)}


@app.get("/api/timetable/room/{room_id}")
def room_view(room_id: int, version_id: int | None = None):
    return {"room_id": room_id,
            "entries": _entries(extra="AND e.room_id = %d" % room_id, version_id=version_id)}


@app.get("/api/timetable/export/excel")
def export_excel(version_id: int | None = None, section_id: int | None = None):
    """Download the formatted timetable workbook.

    The workbook contains only configurable timetable layout, acronym fields,
    and subject catalog formatting; institution-specific document metadata is
    intentionally excluded.
    """
    extra = ""
    if section_id is not None:
        extra = "AND e.section_id = %d" % int(section_id)
    entries = _entries(extra=extra, version_id=version_id)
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
