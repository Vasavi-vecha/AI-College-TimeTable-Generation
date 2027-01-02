"""Build a small verification dataset and ZIP it for the upload endpoint.

Creates ``datasets/verification/small-v1/*.csv`` (same columns the backend
dataset loader expects, including the optional subject acronym fields) and
``datasets/verification/small_dataset.zip`` with forward-slash entry names so
the containerized backend can extract it on Linux.

Scale: 1 department, 6 faculty, 5 subjects (1 lab subject), 2 sections,
3 classrooms + 1 computer lab, 5 days x 6 periods. Demand is well inside
faculty/room/section capacity, so both the anneal and CP-SAT engines must
produce a zero-violation timetable from it.
"""

import csv
import os
import zipfile

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT_DIR = os.path.join(REPO_ROOT, "datasets", "verification", "small-v1")
ZIP_PATH = os.path.join(REPO_ROOT, "datasets", "verification", "small_dataset.zip")
SOURCE = "small-v1"

DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri"]
PERIOD_TIMES = {
    1: ("08:30", "09:20"),
    2: ("09:25", "10:15"),
    3: ("10:20", "11:10"),
    4: ("11:15", "12:05"),
    5: ("12:10", "13:00"),
    6: ("14:00", "14:50"),  # lunch break 13:00-14:00: not contiguous
}


def rows_to_csv(filename, fieldnames, rows):
    path = os.path.join(OUT_DIR, filename)
    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames + ["record_source"])
        writer.writeheader()
        for row in rows:
            payload = dict(row)
            payload["record_source"] = SOURCE
            writer.writerow(payload)


def main():
    os.makedirs(OUT_DIR, exist_ok=True)

    rows_to_csv("departments.csv",
               ["department_id", "department_name", "department_code"],
               [{"department_id": 1, "department_name": "Computer Science",
                 "department_code": "CS"}])

    rows_to_csv("faculty.csv", ["faculty_id", "name", "department_id"],
                [{"faculty_id": fid, "name": name, "department_id": 1} for fid, name in [
                    (1, "Faculty One"), (2, "Faculty Two"), (3, "Faculty Three"),
                    (4, "Faculty Four"), (5, "Faculty Five"), (6, "Faculty Six")]])

    rows_to_csv("subjects.csv",
               ["subject_id", "subject_name", "subject_code", "subject_acronym",
                "subject_sub_acronym", "department_id", "year", "has_lab"],
               [
                   {"subject_id": 1, "subject_name": "Programming Basics",
                    "subject_code": "CS-101", "subject_acronym": "PB",
                    "subject_sub_acronym": "PRG", "department_id": 1, "year": 1,
                    "has_lab": 0},
                   {"subject_id": 2, "subject_name": "Data Structures",
                    "subject_code": "CS-102", "subject_acronym": "DS",
                    "subject_sub_acronym": "LAB", "department_id": 1, "year": 1,
                    "has_lab": 1},
                   {"subject_id": 3, "subject_name": "Discrete Mathematics",
                    "subject_code": "CS-201", "subject_acronym": "DM",
                    "subject_sub_acronym": "MTH", "department_id": 1, "year": 2,
                    "has_lab": 0},
                   {"subject_id": 4, "subject_name": "Operating Systems",
                    "subject_code": "CS-301", "subject_acronym": "OS",
                    "subject_sub_acronym": "SYS", "department_id": 1, "year": 3,
                    "has_lab": 0},
                   {"subject_id": 5, "subject_name": "Software Engineering",
                    "subject_code": "CS-401", "subject_acronym": "SE",
                    "subject_sub_acronym": "ENG", "department_id": 1, "year": 4,
                    "has_lab": 0},
               ])

    rows_to_csv("sections.csv",
               ["section_id", "department_id", "year", "semester", "strength",
                "section_label"],
               [
                   {"section_id": 1, "department_id": 1, "year": 1,
                    "semester": "2026-ODD", "strength": 30, "section_label": "CS-Y1-A"},
                   {"section_id": 2, "department_id": 1, "year": 2,
                    "semester": "2026-ODD", "strength": 25, "section_label": "CS-Y2-A"},
               ])

    rows_to_csv("rooms.csv",
               ["room_id", "room_name", "room_type", "capacity", "equipment",
                "department_id", "building"],
               [
                   {"room_id": 1, "room_name": "A-201", "room_type": "classroom",
                    "capacity": 35, "equipment": "", "department_id": 1,
                    "building": "Block A"},
                   {"room_id": 2, "room_name": "A-202", "room_type": "classroom",
                    "capacity": 40, "equipment": "", "department_id": 1,
                    "building": "Block A"},
                   {"room_id": 3, "room_name": "A-203", "room_type": "classroom",
                    "capacity": 30, "equipment": "", "department_id": 1,
                    "building": "Block A"},
                   {"room_id": 4, "room_name": "Computer Lab 1", "room_type": "lab",
                    "capacity": 40, "equipment": "computer-lab", "department_id": 1,
                    "building": "Block B"},
               ])

    rows_to_csv("room_types.csv", ["room_id", "room_type", "equipment"],
                [{"room_id": rid, "room_type": rtype, "equipment": equip} for rid, rtype, equip in [
                    (1, "classroom", ""), (2, "classroom", ""), (3, "classroom", ""),
                    (4, "lab", "computer-lab")]])

    period_rows = []
    pid = 0
    for day in DAYS:
        for number in range(1, 7):
            pid += 1
            start, end = PERIOD_TIMES[number]
            period_rows.append({"period_id": pid, "day": day,
                                "period_number": number,
                                "start_time": start, "end_time": end})
    rows_to_csv("periods.csv",
                ["period_id", "day", "period_number", "start_time", "end_time"],
                period_rows)

    rows_to_csv("academic_calendar.csv",
                ["academic_year", "semester", "working_days", "holidays"],
                [{"academic_year": "2026-27", "semester": "ODD",
                  "working_days": ",".join(DAYS), "holidays": ""}])

    rows_to_csv("faculty_workload.csv",
                ["faculty_id", "max_daily_hours", "max_weekly_hours"],
                [{"faculty_id": fid, "max_daily_hours": 4, "max_weekly_hours": 12}
                 for fid in range(1, 7)])

    rows_to_csv("faculty_availability.csv",
                ["faculty_id", "day", "unavailable_periods"],
                [{"faculty_id": 1, "day": "Mon", "unavailable_periods": "1"}])

    rows_to_csv("room_availability.csv",
                ["room_id", "day", "unavailable_periods"],
                [{"room_id": 4, "day": "Fri", "unavailable_periods": "6"}])

    rows_to_csv("faculty_subjects.csv", ["faculty_id", "subject_id"], [
        {"faculty_id": 1, "subject_id": 1},
        {"faculty_id": 2, "subject_id": 2},
        {"faculty_id": 1, "subject_id": 3},
        {"faculty_id": 3, "subject_id": 3},
        {"faculty_id": 4, "subject_id": 4},
        {"faculty_id": 5, "subject_id": 5},
        {"faculty_id": 6, "subject_id": 5},
    ])

    rows_to_csv("lab_requirements.csv",
                ["subject_id", "consecutive_periods", "room_type",
                 "required_equipment"],
                [{"subject_id": 2, "consecutive_periods": 2, "room_type": "lab",
                  "required_equipment": "computer-lab"}])

    # Offering plan (theory/practical hours keep faculty weekly caps safe):
    #   section 1: subjects 1,2,3,4; section 2: subjects 1,2,3,5
    plan = [
        # section_id, subject_id, faculty_id, theory_h, practical_h
        (1, 1, 1, 4, 0),
        (1, 2, 2, 3, 2),
        (1, 3, 3, 4, 0),
        (1, 4, 4, 3, 0),
        (2, 1, 1, 4, 0),
        (2, 2, 2, 3, 2),
        (2, 3, 3, 4, 0),
        (2, 5, 5, 3, 0),
    ]
    section_subjects = []
    requirements = []
    for section_id, subject_id, faculty_id, theory_h, practical_h in plan:
        is_lab = subject_id == 2
        weekly = theory_h + practical_h
        section_subjects.append({
            "section_id": section_id, "subject_id": subject_id,
            "faculty_id": faculty_id, "weekly_hours": weekly})
        requirements.append({
            "subject_id": subject_id, "section_id": section_id,
            "theory_hours": theory_h, "practical_hours": practical_h,
            "theory_session_duration": 1,
            "practical_session_duration": 2 if is_lab else 0,
            "session_duration": 2 if is_lab else 1})
    rows_to_csv("section_subjects.csv",
                ["section_id", "subject_id", "faculty_id", "weekly_hours"],
                section_subjects)
    rows_to_csv("subject_requirements.csv",
                ["subject_id", "section_id", "theory_hours", "practical_hours",
                 "theory_session_duration", "practical_session_duration",
                 "session_duration"],
                requirements)

    files = sorted(name for name in os.listdir(OUT_DIR) if name.endswith(".csv"))
    os.makedirs(os.path.dirname(ZIP_PATH), exist_ok=True)
    with zipfile.ZipFile(ZIP_PATH, "w", zipfile.ZIP_DEFLATED) as archive:
        for name in files:
            archive.write(os.path.join(OUT_DIR, name), arcname=name)

    print("wrote", len(files), "CSV files to", OUT_DIR)
    print("zip:", ZIP_PATH, os.path.getsize(ZIP_PATH), "bytes")
    for name in files:
        print("  -", name)


if __name__ == "__main__":
    main()
