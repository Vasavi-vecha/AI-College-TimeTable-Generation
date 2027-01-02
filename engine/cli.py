"""Command-line entry point for the generation agent.

Runs the full pipeline against PostgreSQL:
load inputs -> brute-force solve -> independent validation -> store draft
version + job/report rows -> emit CSV.

Usage (inside the repository Docker network):
  docker compose run --rm backend python -m engine.cli
"""

import os

import psycopg

from engine import db_io, solver, validate

OUTPUT_CSV = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                          "engine", "output", "brute_force_timetable.csv")


def run_pipeline(conn=None, csv_path=None):
    own_conn = conn is None
    if own_conn:
        conn = psycopg.connect(db_io.conninfo())
    try:
        ins = db_io.load_inputs(conn)
        entries, stats = solver.solve(ins)
        violations = validate.validate(ins, entries)
        diagnostics = {
            "algorithm": "optimized-brute-force",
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
            path = db_io.emit_csv(entries, csv_path or OUTPUT_CSV)
        conn.commit()
        result = db_io.write_results(
            conn, entries, stats["runtime_seconds"], violations, diagnostics,
            algorithm="optimized-brute-force", csv_path=path,
        )
        result["diagnostics"] = diagnostics
        return result
    finally:
        if own_conn:
            conn.close()


def main():
    result = run_pipeline()
    print("brute-force generation run")
    print("  job_id        :", result["job_id"])
    print("  version_id    :", result["version_id"])
    print("  version label :", result["label"])
    print("  job status    :", result["status"])
    print("  runtime (s)   :", result["runtime_seconds"])
    print("  violations    :", len(result["violations"]), result["violations"][:5])
    print("  diagnostics   :", result["diagnostics"])
    print("  csv emitted   :", result["csv_path"] or "(none: no valid schedule)")


if __name__ == "__main__":
    main()
