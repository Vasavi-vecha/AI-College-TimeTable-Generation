"""Brute-force scheduling core.

Systematic backtracking over day x period x room combinations for every
session, rejecting a partial assignment the moment it breaks a hard
constraint. The instructor for each offering is preassigned from the eligible
pool (least loaded first, within weekly caps), exactly like the reference
timetable construction, so the search branches only over time and rooms.
Deterministic; no randomness, no LLM.
"""

import os
import time
from collections import defaultdict

from engine.db_io import valid_block_starts


class SearchBudgetExceeded(Exception):
    pass


def build_sessions(ins):
    """One flat session per theory period-block and per practical block."""
    reserved_week = defaultdict(int)
    sessions = []
    for o_idx, off in enumerate(ins.offerings):
        subj = ins.subjects[off["subject_id"]]
        cap = ins.cap_week
        pool = ins.eligible.get(off["subject_id"], [])
        cands = [f for f in pool if reserved_week[f] + off["weekly_hours"] <= cap.get(f, 0)]
        if not cands:
            raise RuntimeError(f"no eligible faculty within weekly cap for subject {off['subject_id']}")
        instructor = min(cands, key=lambda f: (reserved_week[f], f))
        reserved_week[instructor] += off["weekly_hours"]
        off = dict(off)
        off["faculty_id"] = instructor

        lab = ins.lab_req.get(off["subject_id"])
        practical_len = off["practical_len"] or (lab["consecutive"] if lab else 0)
        theory_len = off["theory_len"] or 1
        for _ in range(off["theory_hours"] // theory_len):
            sessions.append({
                "offering": o_idx, "section_id": off["section_id"], "subject_id": off["subject_id"],
                "faculty_id": instructor, "kind": "theory", "duration": theory_len,
                "equipment": "",
            })
        if practical_len:
            for _ in range(off["practical_hours"] // practical_len):
                sessions.append({
                    "offering": o_idx, "section_id": off["section_id"], "subject_id": off["subject_id"],
                    "faculty_id": instructor, "kind": "lab", "duration": practical_len,
                    "equipment": lab["equipment"] if lab else "",
                })
    # most constrained first: labs, bigger sections, stable offering order
    sessions.sort(key=lambda s: (
        0 if s["kind"] == "lab" else 1,
        -ins.sections[s["section_id"]]["strength"],
        s["offering"],
    ))
    offerings = list(ins.offerings)
    return sessions, offerings


def solve(ins, time_limit=None):
    """Return (entries, stats). entries is empty when no valid timetable exists."""
    if time_limit is None:
        time_limit = float(os.environ.get("ENGINE_TIME_LIMIT", "300"))
    deadline = time.monotonic() + time_limit
    sessions, offerings = build_sessions(ins)
    subj_of = {i: o["subject_id"] for i, o in enumerate(offerings)}

    sec_busy, fac_busy, room_busy = set(), set(), set()
    fac_day, fac_week = defaultdict(int), defaultdict(int)
    subj_day, sec_day = defaultdict(int), defaultdict(int)
    entries = []
    stats = {"sessions": len(sessions), "attempts": 0, "backtracks": 0}

    def candidates(sess):
        sec = ins.sections[sess["section_id"]]
        dept = sec["department_id"]
        out = []
        for day_i, day in enumerate(ins.days):
            for start in sorted(valid_block_starts(ins, day, sess["duration"])):
                periods = range(start, start + sess["duration"])
                if any((day, p, sess["faculty_id"]) in fac_busy for p in periods):
                    continue
                if any((day, p) in ins.fac_unavail[sess["faculty_id"]] for p in periods):
                    continue
                suitable = []
                for r in ins.rooms:
                    if sess["kind"] == "lab":
                        if r["room_type"] != "lab" or r["equipment"] != sess["equipment"]:
                            continue
                    else:
                        if r["room_type"] != "classroom" or r["capacity"] < sec["strength"]:
                            continue
                    if any((day, p, r["room_id"]) in room_busy for p in periods):
                        continue
                    if any((day, p) in ins.room_unavail[r["room_id"]] for p in periods):
                        continue
                    suitable.append(r)
                if not suitable:
                    continue
                room = next((r for r in suitable if r["department_id"] == dept), suitable[0])
                # spread sessions across days and subjects across the week
                score = (subj_day[(sess["section_id"], subj_of[sess["offering"]], day)],
                         sec_day[(sess["section_id"], day)],
                         day_i, start)
                out.append((score, day, start, room))
        out.sort(key=lambda c: c[0])
        return [(day, start, room) for _s, day, start, room in out]

    def place(idx):
        if idx == len(sessions):
            return True
        if time.monotonic() > deadline:
            raise SearchBudgetExceeded()
        sess = sessions[idx]
        for day, start, room in candidates(sess):
            periods = range(start, start + sess["duration"])
            if any((day, p, sess["section_id"]) in sec_busy for p in periods):
                continue
            if fac_day[(sess["faculty_id"], day)] + sess["duration"] > ins.cap_day[sess["faculty_id"]]:
                continue
            if fac_week[sess["faculty_id"]] + sess["duration"] > ins.cap_week[sess["faculty_id"]]:
                continue
            stats["attempts"] += 1
            for p in periods:
                sec_busy.add((day, p, sess["section_id"]))
                fac_busy.add((day, p, sess["faculty_id"]))
                room_busy.add((day, p, room["room_id"]))
            fac_day[(sess["faculty_id"], day)] += sess["duration"]
            fac_week[sess["faculty_id"]] += sess["duration"]
            subj_day[(sess["section_id"], subj_of[sess["offering"]], day)] += 1
            sec_day[(sess["section_id"], day)] += 1
            entries.append({
                "section_id": sess["section_id"], "subject_id": sess["subject_id"],
                "faculty_id": sess["faculty_id"], "room_id": room["room_id"],
                "day": day, "start_period": start, "end_period": start + sess["duration"] - 1,
                "duration": sess["duration"], "session_type": sess["kind"],
            })
            if place(idx + 1):
                return True
            entries.pop()
            for p in periods:
                sec_busy.discard((day, p, sess["section_id"]))
                fac_busy.discard((day, p, sess["faculty_id"]))
                room_busy.discard((day, p, room["room_id"]))
            fac_day[(sess["faculty_id"], day)] -= sess["duration"]
            fac_week[sess["faculty_id"]] -= sess["duration"]
            subj_day[(sess["section_id"], subj_of[sess["offering"]], day)] -= 1
            sec_day[(sess["section_id"], day)] -= 1
            stats["backtracks"] += 1
        return False

    started = time.monotonic()
    exhausted = False
    budget_hit = False
    try:
        exhausted = not place(0)
    except SearchBudgetExceeded:
        budget_hit = True
    stats["runtime_seconds"] = round(time.monotonic() - started, 3)
    stats["result"] = "infeasible_budget" if budget_hit else ("infeasible" if exhausted else "feasible")
    stats["entries"] = len(entries)
    return entries, stats
