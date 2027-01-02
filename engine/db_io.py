"""Postgres input/output for the scheduling engine.

load_inputs() reads one snapshot of institutional data (sections, subjects,
requirements, faculty eligibility/workload/availability, rooms, periods) from
PostgreSQL. write_results() stores a generated timetable as a draft version
with its entries and a generation job/report row. Nothing here talks to an
LLM or any HTTP layer.
"""

import csv
import os
from collections import defaultdict
from datetime import datetime

import psycopg
from psycopg.types.json import Jsonb


def conninfo():
    return "host={h} port={p} dbname={d} user={u} password={pw}".format(
        h=os.environ.get("PGHOST", "db"),
        p=os.environ.get("PGPORT", "5432"),
        d=os.environ.get("PGDATABASE", "timetable"),
        u=os.environ.get("PGUSER", "timetable"),
        pw=os.environ.get("PGPASSWORD", "timetable"),
    )


class Inputs:
    """Plain snapshot of everything the solver needs, no ORM involved."""

    def __init__(self):
        self.days = []                       # ordered working day names
        self.max_period_by_day = {}          # day -> highest period number
        self.contiguous_next = {}            # day -> set(p) meaning p -> p+1 has no break gap
        self.periods_by_day = {}             # day -> ordered period numbers that exist
        self.valid_starts = {}               # (day, block_len) -> set of valid start periods
        self.sections = {}                   # section_id -> dict
        self.subjects = {}                   # subject_id -> dict
        self.offerings = []                  # list of dicts (section, subject, faculty, hours)
        self.eligible = defaultdict(list)   # subject_id -> [faculty_id]
        self.cap_day = {}                    # faculty_id -> max daily hours
        self.cap_week = {}                   # faculty_id -> max weekly hours
        self.fac_unavail = defaultdict(set)  # faculty_id -> {(day, period)}
        self.rooms = []                      # list of room dicts
        self.room_unavail = defaultdict(set) # room_id -> {(day, period)}
        self.lab_req = {}                    # subject_id -> dict(consecutive, equipment)


def _period_contiguity(rows):
    """Return ordered days, contiguity map and valid block starts.

    Two adjacent period numbers are contiguous when the next period starts
    right after the previous one ends (small tolerance), so a multi-period
    block never silently crosses the lunch break.
    """
    days, by_day = [], defaultdict(list)
    for day, number, start, end in rows:
        if day not in by_day:
            days.append(day)
        by_day[day].append((number, start, end))
    contiguous_next = {}
    max_period = {}
    periods_by_day = {}
    for day, items in by_day.items():
        items.sort()
        periods_by_day[day] = [number for number, _s, _e in items]
        max_period[day] = items[-1][0]
        nxt = set()
        for (n1, _s1, e1), (n2, s2, _e2) in zip(items, items[1:]):
            if n2 == n1 + 1:
                end_min = e1.hour * 60 + e1.minute
                start_min = s2.hour * 60 + s2.minute
                if start_min - end_min <= 10:
                    nxt.add(n1)
        contiguous_next[day] = nxt
    return days, contiguous_next, max_period, periods_by_day


def valid_block_starts(inputs, day, length):
    """Start periods on `day` where a block of `length` periods fits contiguously."""
    key = (day, length)
    if key not in inputs.valid_starts:
        starts = set()
        if length == 1:
            starts = set(range(1, inputs.max_period_by_day[day] + 1))
        else:
            nxt = inputs.contiguous_next[day]
            for p in range(1, inputs.max_period_by_day[day] - length + 2):
                if all(q in nxt for q in range(p, p + length - 1)):
                    starts.add(p)
        inputs.valid_starts[key] = starts
    return inputs.valid_starts[key]


def load_inputs(conn):
    ins = Inputs()
    with conn.cursor() as cur:
        cur.execute("SELECT day, period_number, start_time, end_time FROM periods ORDER BY period_id")
        rows = cur.fetchall()
    ins.days, ins.contiguous_next, ins.max_period_by_day, ins.periods_by_day = (
        _period_contiguity(rows))

    with conn.cursor() as cur:
        cur.execute("SELECT section_id, department_id, strength, section_label FROM sections")
        for sid, dept, strength, label in cur.fetchall():
            ins.sections[sid] = {"department_id": dept, "strength": strength, "label": label}
        cur.execute("SELECT subject_id, department_id, has_lab, subject_name FROM subjects")
        for sid, dept, has_lab, name in cur.fetchall():
            ins.subjects[sid] = {"department_id": dept, "has_lab": bool(has_lab), "name": name}
        cur.execute(
            "SELECT ss.section_id, ss.subject_id, ss.faculty_id, ss.weekly_hours, "
            "       COALESCE(r.theory_hours, ss.weekly_hours), COALESCE(r.practical_hours, 0), "
            "       COALESCE(r.theory_session_duration, 1), COALESCE(r.practical_session_duration, 0) "
            "FROM section_subjects ss "
            "LEFT JOIN subject_requirements r "
            "       ON r.subject_id = ss.subject_id AND r.section_id = ss.section_id"
        )
        # LEFT JOIN + COALESCE: an offering without a subject_requirements row
        # still gets scheduled (theory hours default to weekly_hours) instead
        # of being silently dropped from the timetable.
        for sec, subj, fac, weekly, th, pr, tl, pl in cur.fetchall():
            ins.offerings.append({
                "section_id": sec, "subject_id": subj, "faculty_id": fac, "weekly_hours": weekly,
                "theory_hours": th, "practical_hours": pr,
                "theory_len": tl or 1, "practical_len": pl or 0,
            })
        cur.execute("SELECT subject_id, faculty_id FROM faculty_subjects")
        for subj, fac in cur.fetchall():
            ins.eligible[subj].append(fac)
        cur.execute("SELECT faculty_id, max_daily_hours, max_weekly_hours FROM faculty_workload")
        for fac, dmax, wmax in cur.fetchall():
            ins.cap_day[fac] = dmax
            ins.cap_week[fac] = wmax
        cur.execute("SELECT faculty_id, day, unavailable_periods FROM faculty_availability")
        for fac, day, periods in cur.fetchall():
            for p in str(periods or "").split(","):
                p = p.strip()
                if p:
                    ins.fac_unavail[fac].add((day, int(p)))
        cur.execute(
            "SELECT room_id, room_name, room_type, capacity, equipment, department_id FROM rooms ORDER BY room_id"
        )
        for rid, name, rtype, cap, equip, dept in cur.fetchall():
            ins.rooms.append({
                "room_id": rid, "name": name, "room_type": rtype, "capacity": cap,
                "equipment": equip or "", "department_id": dept,
            })
        cur.execute("SELECT room_id, day, unavailable_periods FROM room_availability")
        for rid, day, periods in cur.fetchall():
            for p in str(periods or "").split(","):
                p = p.strip()
                if p:
                    ins.room_unavail[rid].add((day, int(p)))
        cur.execute(
            "SELECT subject_id, consecutive_periods, required_equipment FROM lab_requirements"
        )
        for subj, consec, equip in cur.fetchall():
            ins.lab_req[subj] = {"consecutive": consec, "equipment": equip}

    # Eligibility fallback: subjects with no faculty_subjects mapping keep the
    # instructors named on their section_subjects rows, so uploads that only
    # carry per-section assignments remain solvable instead of infeasible.
    assigned = defaultdict(set)
    for offering in ins.offerings:
        if offering["faculty_id"] is not None:
            assigned[offering["subject_id"]].add(offering["faculty_id"])
    for subject_id, faculty_ids in assigned.items():
        if not ins.eligible.get(subject_id):
            ins.eligible[subject_id] = sorted(faculty_ids)
    return ins


def emit_csv(entries, path):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    cols = ["entry_id", "section_id", "subject_id", "faculty_id", "room_id",
            "day", "start_period", "end_period", "duration", "session_type", "record_source"]
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=cols)
        w.writeheader()
        for e in entries:
            row = dict(e)
            row.setdefault("record_source", "cp-sat-v1")
            w.writerow({c: row.get(c, "") for c in cols})
    return path


def write_results(conn, entries, runtime_seconds, violations, diagnostics, algorithm,
                  job_id=None, csv_path=None):
    """Persist job, version, entries and report. Safe to call with an existing job id."""
    label = f"{algorithm}-{datetime.now().strftime('%Y%m%d-%H%M%S')}"

    with conn.transaction():
        with conn.cursor() as cur:
            if job_id is None:
                cur.execute(
                    "INSERT INTO generation_jobs (status, params, started_at) "
                    "VALUES ('running', %s, now()) RETURNING job_id",
                    (Jsonb({"algorithm": algorithm}),),
                )
                job_id = cur.fetchone()[0]
            else:
                cur.execute(
                    "UPDATE generation_jobs "
                    "SET status='running', started_at=coalesce(started_at, now()) "
                    "WHERE job_id=%s",
                    (job_id,),
                )

            if entries:
                status = "infeasible" if violations else "succeeded"

                cur.execute(
                    "INSERT INTO timetable_versions (label, status) "
                    "VALUES (%s, 'draft') RETURNING version_id",
                    (label,),
                )
                version_id = cur.fetchone()[0]

                cur.executemany(
                    "INSERT INTO timetable_entries "
                    "(version_id, section_id, subject_id, faculty_id, room_id, "
                    "day, start_period, end_period, duration, session_type, record_source) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                    [
                        (
                            version_id,
                            e["section_id"],
                            e["subject_id"],
                            e["faculty_id"],
                            e["room_id"],
                            e["day"],
                            e["start_period"],
                            e["end_period"],
                            e["duration"],
                            e["session_type"],
                            e.get("record_source", "cp-sat-v1"),
                        )
                        for e in entries
                    ],
                )
            else:
                # Empty result: distinguish a real constraint contradiction
                # from a budget/model failure reported in diagnostics.
                search_result = (diagnostics or {}).get("search_result")
                status = ("failed" if search_result in
                          ("model_build_timeout", "timeout_or_unknown", "model_invalid")
                          else "infeasible")
                version_id = None

            cur.execute(
                "UPDATE generation_jobs "
                "SET status=%s, finished_at=now() "
                "WHERE job_id=%s",
                (status, job_id),
            )

            cur.execute(
                "INSERT INTO generation_reports "
                "(job_id, violations, diagnostics, runtime_seconds) "
                "VALUES (%s, %s, %s, %s)",
                (
                    job_id,
                    Jsonb(violations),
                    Jsonb(diagnostics),
                    runtime_seconds,
                ),
            )

    return {
        "job_id": job_id,
        "version_id": version_id,
        "label": label,
        "status": status,
        "violations": violations,
        "runtime_seconds": runtime_seconds,
        "csv_path": csv_path,
    }
