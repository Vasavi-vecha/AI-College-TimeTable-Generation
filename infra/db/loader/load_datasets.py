"""Load the generated institutional datasets into PostgreSQL.

Runs inside the `loader` service defined in docker-compose.yml. The datasets
directory is mounted read-only at /datasets, so this script never modifies the
CSVs. Loading is idempotent: every target table is truncated first, so the
result is exactly the state of the CSVs after every run.

Mapping (requirements PDF sections 8.3 and 9):
  departments.csv            -> departments
  faculty.csv                -> faculty
  faculty_availability.csv   -> faculty_availability
  faculty_workload.csv       -> faculty_workload
  faculty_subjects.csv       -> faculty_subjects
  subjects.csv               -> subjects
  sections.csv               -> sections
  section_subjects.csv       -> section_subjects
  subject_requirements.csv   -> subject_requirements
  rooms.csv                  -> rooms
  room_availability.csv      -> room_availability
  periods.csv                -> periods
  academic_calendar.csv      -> academic_years
  lab_requirements.csv       -> lab_requirements
  reference_timetable.csv   -> timetable_versions + timetable_entries
    (stored as the reference baseline for warm starts and benchmarking;
     never as an approved schedule)

room_types.csv is a projection of rooms.csv and is intentionally not loaded.
"""

import csv
import os
import sys

import psycopg

DATA_DIR = os.environ.get("DATA_DIR", "/datasets/institutional")
CONN = "host={host} port={port} dbname={dbname} user={user} password={password}".format(
    host=os.environ.get("PGHOST", "db"),
    port=os.environ.get("PGPORT", "5432"),
    dbname=os.environ.get("PGDATABASE", "timetable"),
    user=os.environ.get("PGUSER", "timetable"),
    password=os.environ.get("PGPASSWORD", "timetable"),
)

# table -> ordered column list exactly as present in the corresponding CSV
TABLES = {
    "departments": ["department_id", "department_name", "department_code", "record_source"],
    "faculty": ["faculty_id", "name", "department_id", "record_source"],
    "subjects": ["subject_id", "subject_name", "subject_code", "subject_acronym",
                 "subject_sub_acronym", "department_id",
                 "year", "has_lab", "record_source"],
    "sections": ["section_id", "department_id", "year", "semester", "strength",
                 "section_label", "record_source"],
    "rooms": ["room_id", "room_name", "room_type", "capacity", "equipment",
              "department_id", "building", "record_source"],
    "periods": ["period_id", "day", "period_number", "start_time", "end_time",
                "record_source"],
    "faculty_availability": ["faculty_id", "day", "unavailable_periods", "record_source"],
    "faculty_workload": ["faculty_id", "max_daily_hours", "max_weekly_hours", "record_source"],
    "faculty_subjects": ["faculty_id", "subject_id", "record_source"],
    "subject_requirements": ["subject_id", "section_id", "theory_hours", "practical_hours",
                             "theory_session_duration", "practical_session_duration",
                             "session_duration", "record_source"],
    "section_subjects": ["section_id", "subject_id", "faculty_id", "weekly_hours",
                         "record_source"],
    "room_availability": ["room_id", "day", "unavailable_periods", "record_source"],
    "lab_requirements": ["subject_id", "consecutive_periods", "room_type",
                         "required_equipment", "record_source"],
}

TRUNCATE_ORDER = [
    "generation_reports", "generation_jobs", "timetable_entries", "timetable_versions",
    "constraints", "lab_requirements", "section_subjects", "subject_requirements",
    "faculty_subjects", "room_availability", "faculty_workload", "faculty_availability",
    "periods", "rooms", "sections", "subjects", "faculty", "departments", "academic_years",
]

INT_COLUMNS = {
    "department_id", "faculty_id", "subject_id", "section_id", "room_id", "period_id",
    "year", "has_lab", "strength", "capacity", "period_number", "theory_hours",
    "practical_hours", "theory_session_duration", "practical_session_duration",
    "session_duration", "weekly_hours", "max_daily_hours", "max_weekly_hours",
    "consecutive_periods", "start_period", "end_period", "duration", "entry_id",
}


def read_csv(filename):
    path = os.path.join(DATA_DIR, filename)
    if not os.path.exists(path):
        raise SystemExit(f"missing dataset file: {path}")
    with open(path, newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def coerce(column, value):
    if column in INT_COLUMNS:
        return None if value == "" else int(value)
    return value


def insert_rows(cur, table, columns, rows):
    placeholders = ", ".join(["%s"] * len(columns))
    sql = f"INSERT INTO {table} ({', '.join(columns)}) VALUES ({placeholders})"
    payload = [tuple(coerce(c, row.get(c, "")) for c in columns) for row in rows]
    cur.executemany(sql, payload)
    return len(payload)


def load_academic_years(cur):
    rows = read_csv("academic_calendar.csv")
    sql = ("INSERT INTO academic_years (academic_year, semester, working_days, holidays, record_source) "
           "VALUES (%s, %s, %s, %s, %s)")
    payload = [(r["academic_year"], r["semester"], r["working_days"], r["holidays"],
                r["record_source"]) for r in rows]
    cur.executemany(sql, payload)
    return len(payload)


def load_reference_timetable(cur):
    rows = read_csv("reference_timetable.csv")
    cur.execute(
        "INSERT INTO timetable_versions (label, status) VALUES (%s, %s) RETURNING version_id",
        ("reference-generated-v1", "reference"),
    )
    version_id = cur.fetchone()[0]
    sql = ("INSERT INTO timetable_entries (version_id, section_id, subject_id, faculty_id, room_id, "
           "day, start_period, end_period, duration, session_type, record_source) "
           "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)")
    payload = [(version_id, int(r["section_id"]), int(r["subject_id"]), int(r["faculty_id"]),
                int(r["room_id"]), r["day"], int(r["start_period"]), int(r["end_period"]),
                int(r["duration"]), r["session_type"], r["record_source"]) for r in rows]
    cur.executemany(sql, payload)
    return len(payload), version_id


def main():
    csv_files = {
        "departments": "departments.csv",
        "faculty": "faculty.csv",
        "faculty_availability": "faculty_availability.csv",
        "faculty_workload": "faculty_workload.csv",
        "faculty_subjects": "faculty_subjects.csv",
        "subjects": "subjects.csv",
        "sections": "sections.csv",
        "section_subjects": "section_subjects.csv",
        "subject_requirements": "subject_requirements.csv",
        "rooms": "rooms.csv",
        "room_availability": "room_availability.csv",
        "periods": "periods.csv",
        "lab_requirements": "lab_requirements.csv",
    }

    print(f"loading datasets from {DATA_DIR}")
    with psycopg.connect(CONN) as conn:
        with conn.transaction():
            with conn.cursor() as cur:
                # Keep existing development volumes compatible with the added
                # acronym fields; fresh volumes receive them from 01_schema.sql.
                cur.execute(
                    "ALTER TABLE subjects "
                    "ADD COLUMN IF NOT EXISTS subject_acronym TEXT NOT NULL DEFAULT '', "
                    "ADD COLUMN IF NOT EXISTS subject_sub_acronym TEXT NOT NULL DEFAULT ''"
                )
                # Keep already-initialized development volumes aligned with the
                # generated seven-period timetable.
                # Update already-initialized development volumes in place; a
                # fresh database receives the same checks from 01_schema.sql.
                cur.execute("""
                    DO $$
                    BEGIN
                        ALTER TABLE periods DROP CONSTRAINT IF EXISTS periods_period_number_check;
                        ALTER TABLE timetable_entries DROP CONSTRAINT IF EXISTS timetable_entries_start_period_check;
                        ALTER TABLE timetable_entries DROP CONSTRAINT IF EXISTS timetable_entries_end_period_check;
                    END $$;
                """)
                cur.execute(f"TRUNCATE {', '.join(TRUNCATE_ORDER)} RESTART IDENTITY")
                cur.execute("""
                    DO $$
                    BEGIN
                        ALTER TABLE periods ADD CONSTRAINT periods_period_number_check
                            CHECK (period_number BETWEEN 1 AND 7);
                        ALTER TABLE timetable_entries ADD CONSTRAINT timetable_entries_start_period_check
                            CHECK (start_period BETWEEN 1 AND 7);
                        ALTER TABLE timetable_entries ADD CONSTRAINT timetable_entries_end_period_check
                            CHECK (end_period BETWEEN 1 AND 7);
                    END $$;
                """)
                counts = {}
                # parents before children
                counts["academic_years"] = load_academic_years(cur)
                for table in ["departments", "faculty", "subjects", "sections", "rooms", "periods"]:
                    counts[table] = insert_rows(cur, table, TABLES[table], read_csv(csv_files[table]))
                for table in ["faculty_availability", "faculty_workload", "faculty_subjects",
                               "subject_requirements", "section_subjects", "room_availability",
                               "lab_requirements"]:
                    counts[table] = insert_rows(cur, table, TABLES[table], read_csv(csv_files[table]))
                entries, version_id = load_reference_timetable(cur)
                counts["timetable_versions"] = 1
                counts["timetable_entries"] = entries

        with conn.cursor() as cur:
            print("\nrow counts now stored in PostgreSQL:")
            for table in ["academic_years", "departments", "faculty", "subjects", "sections",
                          "rooms", "periods", "faculty_availability", "faculty_workload",
                          "faculty_subjects", "subject_requirements", "section_subjects",
                          "room_availability", "lab_requirements", "timetable_versions",
                          "timetable_entries"]:
                cur.execute(f"SELECT count(*) FROM {table}")
                stored = cur.fetchone()[0]
                expected = counts.get(table, "?")
                status = "OK" if stored == expected else "MISMATCH"
                print(f"  {table:24s} expected={expected:<6} stored={stored:<6} {status}")
                if stored != expected:
                    sys.exit(f"count mismatch for {table}")

            cur.execute(
                "SELECT count(*) FROM timetable_entries e "
                "JOIN rooms r ON r.room_id = e.room_id "
                "JOIN sections s ON s.section_id = e.section_id "
                "WHERE (r.room_type = 'classroom' AND e.session_type = 'lab') "
                "   OR (r.room_type = 'lab' AND e.session_type = 'theory') "
                "   OR r.capacity < s.strength"
            )
            bad = cur.fetchone()[0]
            print(f"\nreference sanity check (wrong room type/capacity): {bad} rows")
            if bad:
                sys.exit("reference sanity check failed")
            print(f"reference timetable stored as version_id={version_id} (status='reference')")
    print("dataset load complete")


if __name__ == "__main__":
    main()
