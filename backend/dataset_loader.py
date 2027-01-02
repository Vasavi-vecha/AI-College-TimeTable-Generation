"""Load an uploaded institutional dataset snapshot into PostgreSQL."""

import csv
import os


TRUNCATE_ORDER = [
    # Generation jobs/reports are deliberately preserved. Upload processing
    # creates a queued job before replacing the dataset, and truncating it here
    # would make the frontend's status polling fail.
    "timetable_entries", "timetable_versions",
    "constraints", "lab_requirements", "section_subjects", "subject_requirements",
    "faculty_subjects", "room_availability", "faculty_workload", "faculty_availability",
    "periods", "rooms", "sections", "subjects", "faculty", "departments", "academic_years",
]

REQUIRED_FILES = (
    "departments.csv", "faculty.csv", "subjects.csv", "sections.csv", "rooms.csv",
    "periods.csv", "faculty_availability.csv", "faculty_workload.csv",
    "faculty_subjects.csv", "subject_requirements.csv", "section_subjects.csv",
    "room_availability.csv", "lab_requirements.csv", "academic_calendar.csv",
)

TABLE_COLUMNS = {
    "departments": ["department_id", "department_name", "department_code"],
    "faculty": ["faculty_id", "name", "department_id"],
    "subjects": ["subject_id", "subject_name", "subject_code", "subject_acronym",
                 "subject_sub_acronym", "department_id", "year", "has_lab"],
    "sections": ["section_id", "department_id", "year", "semester", "strength", "section_label"],
    "rooms": ["room_id", "room_name", "room_type", "capacity", "equipment",
              "department_id", "building"],
    "periods": ["period_id", "day", "period_number", "start_time", "end_time"],
    "faculty_availability": ["faculty_id", "day", "unavailable_periods"],
    "faculty_workload": ["faculty_id", "max_daily_hours", "max_weekly_hours"],
    "faculty_subjects": ["faculty_id", "subject_id"],
    "subject_requirements": ["subject_id", "section_id", "theory_hours", "practical_hours",
                             "theory_session_duration", "practical_session_duration", "session_duration"],
    "section_subjects": ["section_id", "subject_id", "faculty_id", "weekly_hours"],
    "room_availability": ["room_id", "day", "unavailable_periods"],
    "lab_requirements": ["subject_id", "consecutive_periods", "room_type", "required_equipment"],
}

# Older/generated snapshots do not need acronym columns; the database schema
# supplies empty defaults and the timetable views already fall back to codes.
OPTIONAL_COLUMNS = {
    "subjects": {"subject_acronym", "subject_sub_acronym"},
}

CSV_TO_TABLE = {
    "departments.csv": "departments",
    "faculty.csv": "faculty",
    "subjects.csv": "subjects",
    "sections.csv": "sections",
    "rooms.csv": "rooms",
    "periods.csv": "periods",
    "faculty_availability.csv": "faculty_availability",
    "faculty_workload.csv": "faculty_workload",
    "faculty_subjects.csv": "faculty_subjects",
    "subject_requirements.csv": "subject_requirements",
    "section_subjects.csv": "section_subjects",
    "room_availability.csv": "room_availability",
    "lab_requirements.csv": "lab_requirements",
}

INT_COLUMNS = {
    "department_id", "faculty_id", "subject_id", "section_id", "room_id", "period_id",
    "year", "has_lab", "strength", "capacity", "period_number", "theory_hours",
    "practical_hours", "theory_session_duration", "practical_session_duration",
    "session_duration", "weekly_hours", "max_daily_hours", "max_weekly_hours",
    "consecutive_periods",
}


def find_csv_files(directory):
    found = {}
    for root, _dirs, files in os.walk(directory):
        for filename in files:
            if filename.lower().endswith(".csv"):
                found.setdefault(filename, os.path.join(root, filename))
    missing = [name for name in REQUIRED_FILES if name not in found]
    if missing:
        raise ValueError("Missing required CSV files: " + ", ".join(missing))
    return found


def read_csv(path):
    with open(path, "r", newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames:
            raise ValueError(f"CSV has no header: {os.path.basename(path)}")
        return list(reader)


def coerce(column, value):
    value = (value or "").strip()
    if column in INT_COLUMNS:
        return None if value == "" else int(value)
    return value


def load_uploaded_dataset(conn, directory, record_source):
    """Atomically replace active institutional data and return row counts."""
    csv_files = find_csv_files(directory)

    with conn.transaction():
        with conn.cursor() as cur:
            cur.execute(
                "ALTER TABLE subjects "
                "ADD COLUMN IF NOT EXISTS subject_acronym TEXT NOT NULL DEFAULT '', "
                "ADD COLUMN IF NOT EXISTS subject_sub_acronym TEXT NOT NULL DEFAULT ''"
            )
            cur.execute(f"TRUNCATE {', '.join(TRUNCATE_ORDER)} RESTART IDENTITY")

            academic_rows = read_csv(csv_files["academic_calendar.csv"])
            cur.executemany(
                "INSERT INTO academic_years "
                "(academic_year, semester, working_days, holidays, record_source) "
                "VALUES (%s, %s, %s, %s, %s)",
                [(row["academic_year"], row["semester"], row["working_days"],
                  row.get("holidays", ""), record_source) for row in academic_rows],
            )

            counts = {"academic_years": len(academic_rows)}
            parent_tables = ["departments", "faculty", "subjects", "sections", "rooms", "periods"]
            child_tables = ["faculty_availability", "faculty_workload", "faculty_subjects",
                            "subject_requirements", "section_subjects", "room_availability",
                            "lab_requirements"]

            for table in parent_tables + child_tables:
                filename = next(name for name, mapped in CSV_TO_TABLE.items() if mapped == table)
                columns = TABLE_COLUMNS[table]
                rows = read_csv(csv_files[filename])
                missing = [
                    column for column in columns
                    if (not rows or column not in rows[0])
                    and column not in OPTIONAL_COLUMNS.get(table, set())
                ]
                if missing:
                    raise ValueError(f"{filename} missing columns: {', '.join(missing)}")

                placeholders = ", ".join(["%s"] * (len(columns) + 1))
                sql = f"INSERT INTO {table} ({', '.join(columns)}, record_source) VALUES ({placeholders})"
                payload = [tuple(coerce(column, row.get(column, "")) for column in columns)
                           + (record_source,) for row in rows]
                cur.executemany(sql, payload)
                counts[table] = len(payload)

    return counts
