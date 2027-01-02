"""Generate relationally consistent sample institutional datasets for the
AI-Powered College-Wide Faculty Timetable Generation Agent.

Scale (requirements PDF, section 8.4):
  departments 3, faculty 60, academic years 4, sections 24, subjects 45,
  classrooms 25, labs 12, working days 5, periods/day 7.

Guarantees (sections 8.3-8.5):
  - every CSV is generated from one shared in-memory model, never independently
  - a reference timetable is constructed greedily and re-validated against every
    hard constraint, so at least one feasible timetable provably exists
  - faculty unavailability and room unavailability are derived only from slots
    the reference timetable leaves unused, so they cannot break feasibility
  - every CSV carries record_source = 'generated-v1' and lives under
    datasets/institutional/, fully separated from benchmark data

Run:
  python scripts/generate_institutional_data.py
Output:
  datasets/institutional/*.csv, reference_timetable.csv, validation_summary.txt
"""

import csv
import itertools
import os
import random
from collections import defaultdict

random.seed(42)

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT_DIR = os.path.join(REPO_ROOT, "datasets", "institutional")
SOURCE = "generated-v1"
SEMESTER = "2025-ODD"

DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri"]
PERIODS_PER_DAY = 7
PERIOD_TIMES = {
    1: ("08:30", "09:20"),
    # Two classes share a block; the 10-minute break follows period 2.
    2: ("09:20", "10:10"),
    3: ("10:20", "11:10"),
    # Fixed lunch break: 11:10-13:10.
    4: ("13:10", "14:00"),
    5: ("14:00", "14:50"),
    # Two more classes share a block; the 10-minute break follows period 5.
    6: ("15:00", "15:50"),
    7: ("15:50", "16:40"),
}
# A 2-period lab block may not cross the lunch break or the end of the day.
LAB_STARTS = [1, 2, 4, 6]

# ---------------------------------------------------------------- entities

DEPARTMENTS = [
    (1, "Computer Science and Engineering", "CSE"),
    (2, "Electronics and Communication Engineering", "ECE"),
    (3, "Mechanical Engineering", "MEC"),
]
DEPT_CODE = {1: "CSE", 2: "ECE", 3: "MEC"}
LAB_EQUIPMENT = {1: "computer-lab", 2: "electronics-lab", 3: "workshop-lab"}
BUILDING = {1: "Academic Block A", 2: "Academic Block B", 3: "Academic Block C"}
LAB_NAME = {1: "Computer Lab", 2: "Electronics Lab", 3: "Workshop Lab"}

SUBJECT_NAMES = {
    1: {
        1: ["Programming Fundamentals", "Engineering Mathematics I", "Digital Logic Basics", "Communication Skills"],
        2: ["Data Structures", "Computer Organization", "Engineering Mathematics II", "Operating Systems"],
        3: ["Computer Networks", "Database Systems", "Compiler Design", "Software Engineering"],
        4: ["Machine Learning", "Distributed Systems", "Cloud Computing"],
    },
    2: {
        1: ["Programming for Engineers", "Engineering Physics", "Circuit Theory", "Engineering Graphics"],
        2: ["Signals and Systems", "Electronic Devices", "Network Analysis", "Electromagnetic Fields"],
        3: ["Digital Communication", "Microprocessors", "Control Systems", "VLSI Design"],
        4: ["Embedded Systems", "Wireless Communication", "Antenna Theory"],
    },
    3: {
        1: ["Engineering Mechanics", "Thermodynamics Fundamentals", "Programming Fundamentals", "Materials Science"],
        2: ["Fluid Mechanics", "Manufacturing Processes", "Kinematics of Machinery", "Thermal Engineering"],
        3: ["Machine Design", "Heat Transfer", "CAD and Manufacturing", "Dynamics of Machinery"],
        4: ["Robotics", "Renewable Energy Systems", "Automobile Engineering"],
    },
}

FIRST_NAMES = ["Aarav", "Ananya", "Rohan", "Meera", "Kabir", "Ishita", "Vikram", "Sneha",
               "Arjun", "Priya", "Nikhil", "Divya", "Rahul", "Kavya", "Suresh", "Lakshmi",
               "Amit", "Pooja", "Ravi", "Neha", "Sanjay", "Aisha", "Karthik", "Ritika",
               "Manoj", "Swathi", "Deepak", "Anjali", "Harish", "Sonal"]
LAST_NAMES = ["Sharma", "Rao", "Nair", "Iyer", "Patel", "Reddy", "Gupta", "Menon",
              "Joshi", "Verma", "Naidu", "Bose", "Chawla", "Desai", "Kulkarni", "Mishra",
              "Pillai", "Saxena", "Bhatt", "Kapoor", "Raghavan", "Shetty", "Malhotra", "Ghosh",
              "Agarwal", "Krishnan", "Bansal", "Dutta", "Chopra", "Mehta"]
NAME_POOL = [f"{a} {b}" for a, b in itertools.product(FIRST_NAMES, LAST_NAMES)]
assert len(NAME_POOL) == len(set(NAME_POOL)) == 900
FACULTY_NAMES = random.sample(NAME_POOL, 60)
assert len(set(FACULTY_NAMES)) == 60

subjects = []  # dicts: id, name, code, dept, year, is_lab
sid = 0
for dept_id, per_year in SUBJECT_NAMES.items():
    for year in (1, 2, 3, 4):
        for idx, name in enumerate(per_year[year]):
            sid += 1
            subjects.append({
                "subject_id": sid,
                "subject_name": name,
                "subject_code": f"{DEPT_CODE[dept_id]}-{year}{idx + 1:02d}",
                "department_id": dept_id,
                "year": year,
                # within a dept-year group, every second subject carries a lab
                "is_lab": idx % 2 == 1,
                "equipment": LAB_EQUIPMENT[dept_id] if idx % 2 == 1 else "",
            })
assert len(subjects) == 45

# sections: 3 departments x 4 years x 2 sections
sections = []
sec_id = 0
for dept_id, _, _ in DEPARTMENTS:
    for year in (1, 2, 3, 4):
        for letter in ("A", "B"):
            sec_id += 1
            sections.append({
                "section_id": sec_id,
                "department_id": dept_id,
                "year": year,
                "semester": SEMESTER,
                "strength": random.randint(45, 60),
                "label": f"{DEPT_CODE[dept_id]}-Y{year}-{letter}",
            })
assert len(sections) == 24

# rooms: 25 classrooms + 12 labs
rooms = []
room_id = 0
CLASSROOM_PER_DEPT = {1: 9, 2: 8, 3: 8}
CLASS_CAPS = [56, 62, 62, 68, 68, 75, 75, 90, 90]
for dept_id, count in CLASSROOM_PER_DEPT.items():
    for n in range(count):
        room_id += 1
        rooms.append({
            "room_id": room_id,
            "room_name": f"{chr(64 + dept_id)}-{101 + n}",
            "room_type": "classroom",
            "capacity": CLASS_CAPS[(room_id - 1) % len(CLASS_CAPS)],
            "equipment": "",
            "department_id": dept_id,
            "building": BUILDING[dept_id],
        })
assert sum(CLASSROOM_PER_DEPT.values()) == 25
LAB_PER_DEPT = {1: 5, 2: 4, 3: 3}
for dept_id, count in LAB_PER_DEPT.items():
    for n in range(1, count + 1):
        room_id += 1
        rooms.append({
            "room_id": room_id,
            "room_name": f"{LAB_NAME[dept_id]} {n}",
            "room_type": "lab",
            "capacity": random.choice([62, 66, 72]),
            "equipment": LAB_EQUIPMENT[dept_id],
            "department_id": dept_id,
            "building": BUILDING[dept_id],
        })
assert len(rooms) == 37 and sum(LAB_PER_DEPT.values()) == 12

# faculty: 20 per department; ids 1..60
faculty = []
fac_by_dept = defaultdict(list)
name_iter = iter(FACULTY_NAMES)
for dept_id, _, _ in DEPARTMENTS:
    for _ in range(20):
        fid = len(faculty) + 1
        faculty.append({"faculty_id": fid, "name": next(name_iter), "department_id": dept_id})
        fac_by_dept[dept_id].append(fid)
assert len(faculty) == 60

# cross-department shared faculty: dept 1 lends to dept 2 subjects, 2->3, 3->1
SHARED = {1: fac_by_dept[1][2:4], 2: fac_by_dept[2][5:7], 3: fac_by_dept[3][8:10]}
LENDER = {2: 1, 3: 2, 1: 3}  # subject dept -> lender dept whose faculty are also eligible

subject_eligible = {}
for s in subjects:
    pool = list(fac_by_dept[s["department_id"]]) + list(SHARED[LENDER[s["department_id"]]])
    subject_eligible[s["subject_id"]] = pool

# workload caps: every faculty can absorb the reference load with headroom
faculty_workload = []
for f in faculty:
    fid = f["faculty_id"]
    faculty_workload.append({
        "faculty_id": fid,
        "max_daily_hours": 5 if fid % 3 == 0 else 6,
        "max_weekly_hours": 14 if fid % 4 == 0 else (16 if fid % 4 in (1, 2) else 18),
    })
CAP_DAY = {w["faculty_id"]: w["max_daily_hours"] for w in faculty_workload}
CAP_WEEK = {w["faculty_id"]: w["max_weekly_hours"] for w in faculty_workload}

# ------------------------------------------------- section-subject plans

section_subjects = []   # rows for section_subjects.csv
requirements = []       # rows for subject_requirements.csv
sessions = []           # flat teaching units to place in the reference timetable
ss_id = 0

subj_by_dept_year = defaultdict(list)
for s in subjects:
    subj_by_dept_year[(s["department_id"], s["year"])].append(s)

fac_week_reserved = defaultdict(int)
subject_index = {s["subject_id"]: s for s in subjects}

for sec in sections:
    key = (sec["department_id"], sec["year"])
    for idx, s in enumerate(subj_by_dept_year[key]):
        ss_id += 1
        is_lab = s["is_lab"]
        # Use the seven-period day for a fuller, more realistic weekly plan;
        # labs retain two practical hours and get six theory hours.
        theory_hours = 6 if is_lab else (8 if idx % 4 == 0 else 7)
        practical_hours = 2 if is_lab else 0
        weekly = theory_hours + practical_hours

        # one named instructor for the whole section-subject offering
        cands = [f for f in subject_eligible[s["subject_id"]]
                 if fac_week_reserved[f] + weekly <= CAP_WEEK[f]]
        cands.sort(key=lambda f: (fac_week_reserved[f], f))
        instructor = cands[0]
        fac_week_reserved[instructor] += weekly

        section_subjects.append({
            "section_id": sec["section_id"], "subject_id": s["subject_id"],
            "weekly_hours": weekly, "faculty_id": instructor,
        })
        requirements.append({
            "subject_id": s["subject_id"], "section_id": sec["section_id"],
            "theory_hours": theory_hours, "practical_hours": practical_hours,
            "theory_session_duration": 1,
            "practical_session_duration": 2 if is_lab else 0,
            "session_duration": 2 if is_lab else 1,
        })
        for _ in range(theory_hours):
            sessions.append({
                "ss": ss_id, "section": sec, "subject": s, "faculty_id": instructor,
                "kind": "theory", "duration": 1, "equipment": "",
            })
        for _ in range(practical_hours // 2):
            sessions.append({
                "ss": ss_id, "section": sec, "subject": s, "faculty_id": instructor,
                "kind": "lab", "duration": 2, "equipment": s["equipment"],
            })

sec_load = defaultdict(int)
for ss in section_subjects:
    sec_load[ss["section_id"]] += ss["weekly_hours"]
assert all(v <= 34 for v in sec_load.values()), sec_load

# ------------------------------------------------- reference timetable

sec_busy, fac_busy, room_busy = set(), set(), set()
fac_day_load = defaultdict(int)
subj_day_count = defaultdict(int)  # (section_id, subject_id, day) -> sessions
sec_day_count = defaultdict(int)
entries = []

sessions.sort(key=lambda x: (0 if x["kind"] == "lab" else 1, -x["section"]["strength"], x["ss"]))

for sess in sessions:
    sec, subj = sess["section"], sess["subject"]
    sec_id_key = sec["section_id"]
    best = None
    for day_i, day in enumerate(DAYS):
        starts = LAB_STARTS if sess["duration"] == 2 else range(1, PERIODS_PER_DAY + 1)
        for start in starts:
            periods = range(start, start + sess["duration"])
            if any((day, p, sec_id_key) in sec_busy for p in periods):
                continue
            if any((day, p, sess["faculty_id"]) in fac_busy for p in periods):
                continue
            if fac_day_load[(sess["faculty_id"], day)] + sess["duration"] > CAP_DAY[sess["faculty_id"]]:
                continue
            suitable = []
            for r in rooms:
                if sess["kind"] == "lab":
                    if r["room_type"] != "lab" or r["equipment"] != sess["equipment"]:
                        continue
                else:
                    if r["room_type"] != "classroom" or r["capacity"] < sec["strength"]:
                        continue
                if any((day, p, r["room_id"]) in room_busy for p in periods):
                    continue
                suitable.append(r)
            if not suitable:
                continue
            room = next((r for r in suitable if r["department_id"] == sec["department_id"]), suitable[0])
            same_subj_day = subj_day_count[(sec_id_key, subj["subject_id"], day)]
            score = (same_subj_day, sec_day_count[(sec_id_key, day)], day_i, start)
            if best is None or score < best[0]:
                best = (score, day, start, room)
        if best is not None and best[0][0] == 0 and best[0][1] <= 2:
            break
    if best is None:
        raise SystemExit(f"no feasible slot found for session {sess}")
    _, day, start, room = best
    for p in range(start, start + sess["duration"]):
        sec_busy.add((day, p, sec_id_key))
        fac_busy.add((day, p, sess["faculty_id"]))
        room_busy.add((day, p, room["room_id"]))
    fac_day_load[(sess["faculty_id"], day)] += sess["duration"]
    subj_day_count[(sec_id_key, subj["subject_id"], day)] += 1
    sec_day_count[(sec_id_key, day)] += 1
    entries.append({
        "entry_id": len(entries) + 1,
        "section_id": sec["section_id"], "subject_id": subj["subject_id"],
        "faculty_id": sess["faculty_id"], "room_id": room["room_id"],
        "day": day, "start_period": start, "end_period": start + sess["duration"] - 1,
        "duration": sess["duration"], "session_type": sess["kind"],
    })

# unavailability derived only from unused slots, so feasibility is preserved
fac_used = defaultdict(set)
for (day, p, fid) in fac_busy:
    fac_used[fid].add((day, p))
faculty_availability = []
for f in faculty:
    fid = f["faculty_id"]
    if fid % 5 != 0:
        continue
    free = [(d, p) for d in DAYS for p in range(1, PERIODS_PER_DAY + 1)
            if (d, p) not in fac_used[fid]]
    blocked = random.sample(free, 3)
    by_day = defaultdict(list)
    for d, p in blocked:
        by_day[d].append(p)
    for d, ps in by_day.items():
        faculty_availability.append({
            "faculty_id": fid, "day": d, "unavailable_periods": ",".join(map(str, sorted(ps))),
        })

room_used = defaultdict(set)
for (day, p, rid) in room_busy:
    room_used[rid].add((day, p))
room_availability = []
for rid in (2, 9, 16, 30):
    free = [(d, p) for d in DAYS for p in range(1, PERIODS_PER_DAY + 1)
            if (d, p) not in room_used[rid]]
    blocked = random.sample(free, 2)
    by_day = defaultdict(list)
    for d, p in blocked:
        by_day[d].append(p)
    for d, ps in by_day.items():
        room_availability.append({
            "room_id": rid, "day": d, "unavailable_periods": ",".join(map(str, sorted(ps))),
        })

# ------------------------------------------------- hard-constraint validation

errors = []
sec_by_id = {s["section_id"]: s for s in sections}
room_by_id = {r["room_id"]: r for r in rooms}
unavail = defaultdict(set)
for row in faculty_availability:
    for p in row["unavailable_periods"].split(","):
        unavail[row["faculty_id"]].add((row["day"], int(p)))
room_unavail = defaultdict(set)
for row in room_availability:
    for p in row["unavailable_periods"].split(","):
        room_unavail[row["room_id"]].add((row["day"], int(p)))

slot_owner = defaultdict(list)
for e in entries:
    for p in range(e["start_period"], e["end_period"] + 1):
        slot_owner[("sec", e["section_id"], e["day"], p)].append(e["entry_id"])
        slot_owner[("fac", e["faculty_id"], e["day"], p)].append(e["entry_id"])
        slot_owner[("room", e["room_id"], e["day"], p)].append(e["entry_id"])
for key, ids in slot_owner.items():
    if len(ids) > 1:
        errors.append(f"double booking {key}: entries {ids}")

for e in entries:
    sec, subj, room = sec_by_id[e["section_id"]], subject_index[e["subject_id"]], room_by_id[e["room_id"]]
    if room["capacity"] < sec["strength"]:
        errors.append(f"capacity violation entry {e['entry_id']}")
    if e["session_type"] == "lab":
        if room["room_type"] != "lab" or room["equipment"] != subj["equipment"]:
            errors.append(f"lab suitability violation entry {e['entry_id']}")
        if not (e["start_period"] in LAB_STARTS and e["end_period"] == e["start_period"] + 1):
            errors.append(f"lab not consecutive/valid entry {e['entry_id']}")
    else:
        if room["room_type"] != "classroom":
            errors.append(f"theory in lab entry {e['entry_id']}")
    if e["faculty_id"] not in subject_eligible[e["subject_id"]]:
        errors.append(f"ineligible faculty entry {e['entry_id']}")
    for p in range(e["start_period"], e["end_period"] + 1):
        if (e["day"], p) in unavail[e["faculty_id"]]:
            errors.append(f"faculty unavailable entry {e['entry_id']}")
        if (e["day"], p) in room_unavail[e["room_id"]]:
            errors.append(f"room unavailable entry {e['entry_id']}")

covered = defaultdict(int)
required = defaultdict(int)
for req, ss in zip(requirements, section_subjects):
    required[(req["subject_id"], req["section_id"])] = req["theory_hours"] + req["practical_hours"]
for e in entries:
    covered[(e["subject_id"], e["section_id"])] += e["duration"]
if covered != required:
    for k in set(covered) | set(required):
        if covered.get(k, 0) != required.get(k, 0):
            errors.append(f"coverage mismatch {k}: {covered.get(k, 0)} != {required.get(k, 0)}")

day_load = defaultdict(int)
week_load = defaultdict(int)
for e in entries:
    day_load[(e["faculty_id"], e["day"])] += e["duration"]
    week_load[e["faculty_id"]] += e["duration"]
for (fid, d), load in day_load.items():
    if load > CAP_DAY[fid]:
        errors.append(f"daily workload violation faculty {fid} day {d}")
for fid, load in week_load.items():
    if load > CAP_WEEK[fid]:
        errors.append(f"weekly workload violation faculty {fid}")

if errors:
    raise SystemExit("reference timetable validation failed:\n" + "\n".join(errors[:20]))

# ------------------------------------------------- CSV output

os.makedirs(OUT_DIR, exist_ok=True)


def write_csv(name, fieldnames, rows):
    path = os.path.join(OUT_DIR, name)
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=fieldnames + ["record_source"])
        w.writeheader()
        for row in rows:
            out = dict(row)
            out["record_source"] = SOURCE
            w.writerow(out)
    print(f"  {name:32s} rows={len(rows)}")


print("Writing generated datasets to", OUT_DIR)

write_csv("departments.csv",
          ["department_id", "department_name", "department_code"],
          [{"department_id": d, "department_name": n, "department_code": c} for d, n, c in DEPARTMENTS])

write_csv("faculty.csv",
          ["faculty_id", "name", "department_id"],
          faculty)

write_csv("faculty_availability.csv",
          ["faculty_id", "day", "unavailable_periods"],
          faculty_availability)

write_csv("faculty_workload.csv",
          ["faculty_id", "max_daily_hours", "max_weekly_hours"],
          faculty_workload)

write_csv("faculty_subjects.csv",
          ["faculty_id", "subject_id"],
          [{"faculty_id": f, "subject_id": s["subject_id"]}
           for s in subjects for f in subject_eligible[s["subject_id"]]])

write_csv("subjects.csv",
          ["subject_id", "subject_name", "subject_code", "department_id", "year", "has_lab"],
          [{"subject_id": s["subject_id"], "subject_name": s["subject_name"],
            "subject_code": s["subject_code"], "department_id": s["department_id"],
            "year": s["year"], "has_lab": int(s["is_lab"])} for s in subjects])

write_csv("sections.csv",
          ["section_id", "department_id", "year", "semester", "strength", "section_label"],
          [{"section_id": s["section_id"], "department_id": s["department_id"],
            "year": s["year"], "semester": s["semester"], "strength": s["strength"],
            "section_label": s["label"]} for s in sections])

write_csv("section_subjects.csv",
          ["section_id", "subject_id", "faculty_id", "weekly_hours"],
          section_subjects)

write_csv("subject_requirements.csv",
          ["subject_id", "section_id", "theory_hours", "practical_hours",
           "theory_session_duration", "practical_session_duration", "session_duration"],
          requirements)

write_csv("rooms.csv",
          ["room_id", "room_name", "room_type", "capacity", "equipment", "department_id", "building"],
          rooms)

write_csv("room_types.csv",
          ["room_id", "room_type", "equipment"],
          [{"room_id": r["room_id"], "room_type": r["room_type"], "equipment": r["equipment"]}
           for r in rooms])

write_csv("room_availability.csv",
          ["room_id", "day", "unavailable_periods"],
          room_availability)

period_rows = []
pid = 0
for day in DAYS:
    for p in range(1, PERIODS_PER_DAY + 1):
        pid += 1
        st, en = PERIOD_TIMES[p]
        period_rows.append({"period_id": pid, "day": day, "period_number": p,
                            "start_time": st, "end_time": en})
write_csv("periods.csv",
          ["period_id", "day", "period_number", "start_time", "end_time"],
          period_rows)

write_csv("academic_calendar.csv",
          ["academic_year", "semester", "working_days", "holidays"],
          [{"academic_year": "2025-26", "semester": "ODD",
            "working_days": ",".join(DAYS), "holidays": "2025-10-02;2025-10-21"}])

write_csv("lab_requirements.csv",
          ["subject_id", "consecutive_periods", "room_type", "required_equipment"],
          [{"subject_id": s["subject_id"], "consecutive_periods": 2,
            "room_type": "lab", "required_equipment": s["equipment"]}
           for s in subjects if s["is_lab"]])

write_csv("reference_timetable.csv",
          ["entry_id", "section_id", "subject_id", "faculty_id", "room_id",
           "day", "start_period", "end_period", "duration", "session_type"],
          entries)

# summary -------------------------------------------------------------

theory_entries = [e for e in entries if e["session_type"] == "theory"]
lab_entries = [e for e in entries if e["session_type"] == "lab"]
room_time_used = sum(e["duration"] for e in entries)
usable_room_time = len(rooms) * len(DAYS) * PERIODS_PER_DAY
summary = [
    "Generated dataset creation and reference-timetable validation",
    "=" * 68,
    f"record_source tag          : {SOURCE}",
    f"departments                 : {len(DEPARTMENTS)}",
    f"faculty                     : {len(faculty)}",
    f"academic years covered      : 4 (sections span years 1-4)",
    f"sections                    : {len(sections)}",
    f"subjects                    : {len(subjects)} (lab subjects: {sum(1 for s in subjects if s['is_lab'])})",
    f"classrooms                  : {sum(CLASSROOM_PER_DEPT.values())}",
    f"labs                        : {sum(LAB_PER_DEPT.values())}",
    f"working days / periods/day  : {len(DAYS)} / {PERIODS_PER_DAY}",
    "daily breaks                : 10:10-10:20, 11:10-13:10 (lunch), and 14:50-15:00",
    f"section_subject offerings   : {len(section_subjects)}",
    f"reference entries           : {len(entries)} (theory {len(theory_entries)}, lab {len(lab_entries)})",
    f"periods scheduled in total  : {sum(e['duration'] for e in entries)}",
    f"max section weekly load     : {max(sec_load.values())} of {len(DAYS) * PERIODS_PER_DAY} slots",
    f"max faculty weekly load     : {max(week_load.values())} (tightest cap {min(CAP_WEEK.values())})",
    f"room utilization (reference): {room_time_used / usable_room_time:.3f}",
    f"faculty with unavailability : {len({r['faculty_id'] for r in faculty_availability})}",
    f"rooms with unavailability   : {len({r['room_id'] for r in room_availability})}",
    "",
    "Hard-constraint validation of reference timetable: PASSED",
    "  - zero faculty / room / section double bookings",
    "  - weekly theory and practical coverage equals requirements for every offering",
    "  - lab sessions occupy 2 consecutive periods without crossing the lunch break",
    "  - room capacity, room type and lab equipment match every session",
    "  - faculty teach only subjects they are mapped to",
    "  - faculty daily and weekly workload caps respected",
    "  - faculty and room unavailability windows never overlap scheduled sessions",
    "",
    "All rows are generated sample records for development and testing;",
    "they do not describe any real institution or person.",
]
with open(os.path.join(OUT_DIR, "validation_summary.txt"), "w", encoding="utf-8") as fh:
    fh.write("\n".join(summary) + "\n")
print("\n".join(summary))
print("\nReference timetable validated: PASSED")
