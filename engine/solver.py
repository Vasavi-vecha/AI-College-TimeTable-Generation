"""Optimized brute-force scheduling core.

The search is a deterministic backtracking constraint solver.  It precomputes
all static room/time domains, then applies dynamic minimum-remaining-values
ordering and forward checks to reject dead branches before deeper recursion.
"""

import os
import time
from collections import defaultdict

from engine.db_io import valid_block_starts


class SearchBudgetExceeded(Exception):
    """Raised when the configured search time budget has been exhausted."""


def build_sessions(ins):
    """Create flat theory and practical sessions and preassign faculty."""
    reserved_week = defaultdict(int)
    sessions = []

    for offering_index, off in enumerate(ins.offerings):
        pool = ins.eligible.get(off["subject_id"], [])
        candidates = [
            faculty_id for faculty_id in pool
            if reserved_week[faculty_id] + off["weekly_hours"] <= ins.cap_week.get(faculty_id, 0)
        ]
        if not candidates:
            raise RuntimeError(
                f"no eligible faculty within weekly cap for subject {off['subject_id']}"
            )

        instructor = min(
            candidates,
            key=lambda faculty_id: (
                reserved_week[faculty_id] / ins.cap_week.get(faculty_id, 1),
                reserved_week[faculty_id],
                faculty_id,
            ),
        )
        reserved_week[instructor] += off["weekly_hours"]

        lab = ins.lab_req.get(off["subject_id"])
        practical_len = off["practical_len"] or (lab["consecutive"] if lab else 0)
        theory_len = off["theory_len"] or 1

        theory_count = off["theory_hours"] // theory_len
        practical_count = off["practical_hours"] // practical_len if practical_len else 0

        for session_number in range(theory_count):
            sessions.append({
                "session_id": len(sessions),
                "offering": offering_index,
                "section_id": off["section_id"],
                "subject_id": off["subject_id"],
                "faculty_id": instructor,
                "kind": "theory",
                "duration": theory_len,
                "equipment": "",
                "session_number": session_number,
            })

        for session_number in range(practical_count):
            sessions.append({
                "session_id": len(sessions),
                "offering": offering_index,
                "section_id": off["section_id"],
                "subject_id": off["subject_id"],
                "faculty_id": instructor,
                "kind": "lab",
                "duration": practical_len,
                "equipment": lab["equipment"] if lab else "",
                "session_number": session_number,
            })

    return sessions, list(ins.offerings)


def solve(ins, time_limit=None):
    """Return ``(entries, stats)``; entries is empty if no schedule is found."""
    if time_limit is None:
        time_limit = float(os.environ.get("ENGINE_TIME_LIMIT", "300"))

    deadline = time.monotonic() + time_limit
    sessions, offerings = build_sessions(ins)
    sessions.sort(key=lambda session: (
        0 if session["kind"] == "lab" else 1,
        -ins.sections[session["section_id"]]["strength"],
        session["offering"],
        session["session_number"],
    ))
    for session_id, session in enumerate(sessions):
        session["session_id"] = session_id
    subj_of = {index: offering["subject_id"] for index, offering in enumerate(offerings)}

    sec_busy, fac_busy, room_busy = set(), set(), set()
    fac_day = defaultdict(int)
    fac_week = defaultdict(int)
    subj_day = defaultdict(int)
    sec_day = defaultdict(int)
    entries = []

    stats = {
        "sessions": len(sessions),
        "attempts": 0,
        "backtracks": 0,
        "forward_checks": 0,
        "nodes": 0,
    }

    # Static domains contain every placement permitted by room/faculty
    # availability and room suitability.  Dynamic busy-state checks are cheap.
    static_domains = []
    rooms_by_id = {room["room_id"]: room for room in ins.rooms}

    for session in sessions:
        section = ins.sections[session["section_id"]]
        department_id = section["department_id"]
        domain = []

        for day_index, day in enumerate(ins.days):
            for start in sorted(valid_block_starts(ins, day, session["duration"])):
                periods = tuple(range(start, start + session["duration"]))
                if any((day, period, session["faculty_id"]) in fac_busy for period in periods):
                    continue
                if any((day, period) in ins.fac_unavail[session["faculty_id"]] for period in periods):
                    continue

                suitable_rooms = []
                for room in ins.rooms:
                    if session["kind"] == "lab":
                        if room["room_type"] != "lab" or room["equipment"] != session["equipment"]:
                            continue
                    elif room["room_type"] != "classroom" or room["capacity"] < section["strength"]:
                        continue

                    if any((day, period) in ins.room_unavail[room["room_id"]] for period in periods):
                        continue
                    suitable_rooms.append(room)

                if not suitable_rooms:
                    continue

                suitable_rooms.sort(key=lambda room: (
                    0 if room["department_id"] == department_id else 1,
                    room["capacity"],
                    room["room_id"],
                ))
                for room in suitable_rooms:
                    domain.append((day_index, day, start, periods, room))

        static_domains.append(domain)

    def feasible_placements(session, remaining=None):
        """Return placements allowed by the current search state."""
        result = []
        for _day_index, day, start, periods, room in static_domains[session["session_id"]]:
            if any((day, period, session["section_id"]) in sec_busy for period in periods):
                continue
            if any((day, period, session["faculty_id"]) in fac_busy for period in periods):
                continue
            if any((day, period, room["room_id"]) in room_busy for period in periods):
                continue
            if fac_day[(session["faculty_id"], day)] + session["duration"] > ins.cap_day[session["faculty_id"]]:
                continue
            if fac_week[session["faculty_id"]] + session["duration"] > ins.cap_week[session["faculty_id"]]:
                continue

            subject_id = subj_of[session["offering"]]
            score = (
                subj_day[(session["section_id"], subject_id, day)],
                sec_day[(session["section_id"], day)],
                _day_index,
                start,
                room["room_id"],
            )
            result.append((score, day, start, periods, room))

        result.sort(key=lambda item: item[0])
        return [(day, start, periods, room) for _score, day, start, periods, room in result]

    def forward_check(remaining):
        """Return False immediately if any remaining session has no domain."""
        for session in remaining:
            stats["forward_checks"] += 1
            if not feasible_placements(session):
                return False
        return True

    # Failed-state cache.  The busy sets are represented compactly by entries
    # already placed, while remaining sessions are identified by session_id.
    failed_states = set()

    def state_key(remaining):
        return (
            tuple(sorted(session["session_id"] for session in remaining)),
            tuple(sorted((day, period, sid) for day, period, sid in sec_busy)),
            tuple(sorted((day, period, fid) for day, period, fid in fac_busy)),
            tuple(sorted((day, period, rid) for day, period, rid in room_busy)),
        )

    def search(remaining):
        if not remaining:
            return True
        if time.monotonic() > deadline:
            raise SearchBudgetExceeded()

        stats["nodes"] += 1

        key = state_key(remaining)
        if key in failed_states:
            stats["backtracks"] += 1
            return False

        domains = []
        for session in remaining:
            placements = feasible_placements(session)
            if not placements:
                failed_states.add(key)
                stats["backtracks"] += 1
                return False
            domains.append((len(placements), session, placements))

        if not forward_check(remaining):
            failed_states.add(key)
            return False

        domains.sort(key=lambda item: (
            item[0],
            0 if item[1]["kind"] == "lab" else 1,
            -item[1]["duration"],
            -ins.sections[item[1]["section_id"]]["strength"],
            item[1]["offering"],
            item[1]["session_number"],
        ))
        _domain_size, session, placements = domains[0]
        next_remaining = [item for item in remaining if item is not session]

        for day, start, periods, room in placements:
            if time.monotonic() > deadline:
                raise SearchBudgetExceeded()

            stats["attempts"] += 1
            for period in periods:
                sec_busy.add((day, period, session["section_id"]))
                fac_busy.add((day, period, session["faculty_id"]))
                room_busy.add((day, period, room["room_id"]))

            fac_day[(session["faculty_id"], day)] += session["duration"]
            fac_week[session["faculty_id"]] += session["duration"]
            subject_id = subj_of[session["offering"]]
            subj_day[(session["section_id"], subject_id, day)] += 1
            sec_day[(session["section_id"], day)] += 1

            entries.append({
                "section_id": session["section_id"],
                "subject_id": session["subject_id"],
                "faculty_id": session["faculty_id"],
                "room_id": room["room_id"],
                "day": day,
                "start_period": start,
                "end_period": start + session["duration"] - 1,
                "duration": session["duration"],
                "session_type": session["kind"],
            })

            if search(next_remaining):
                return True

            entries.pop()
            for period in periods:
                sec_busy.discard((day, period, session["section_id"]))
                fac_busy.discard((day, period, session["faculty_id"]))
                room_busy.discard((day, period, room["room_id"]))

            fac_day[(session["faculty_id"], day)] -= session["duration"]
            fac_week[session["faculty_id"]] -= session["duration"]
            subj_day[(session["section_id"], subject_id, day)] -= 1
            sec_day[(session["section_id"], day)] -= 1
            stats["backtracks"] += 1

        failed_states.add(key)
        return False

    def place(index):
        if index == len(sessions):
            return True
        if time.monotonic() > deadline:
            raise SearchBudgetExceeded()

        session = sessions[index]
        stats["nodes"] += 1

        for day, start, periods, room in feasible_placements(session):
            if time.monotonic() > deadline:
                raise SearchBudgetExceeded()

            if fac_day[(session["faculty_id"], day)] + session["duration"] > ins.cap_day[session["faculty_id"]]:
                continue
            if fac_week[session["faculty_id"]] + session["duration"] > ins.cap_week[session["faculty_id"]]:
                continue

            stats["attempts"] += 1
            for period in periods:
                sec_busy.add((day, period, session["section_id"]))
                fac_busy.add((day, period, session["faculty_id"]))
                room_busy.add((day, period, room["room_id"]))

            fac_day[(session["faculty_id"], day)] += session["duration"]
            fac_week[session["faculty_id"]] += session["duration"]
            subject_id = subj_of[session["offering"]]
            subj_day[(session["section_id"], subject_id, day)] += 1
            sec_day[(session["section_id"], day)] += 1

            entries.append({
                "section_id": session["section_id"],
                "subject_id": session["subject_id"],
                "faculty_id": session["faculty_id"],
                "room_id": room["room_id"],
                "day": day,
                "start_period": start,
                "end_period": start + session["duration"] - 1,
                "duration": session["duration"],
                "session_type": session["kind"],
            })

            if place(index + 1):
                return True

            entries.pop()
            for period in periods:
                sec_busy.discard((day, period, session["section_id"]))
                fac_busy.discard((day, period, session["faculty_id"]))
                room_busy.discard((day, period, room["room_id"]))

            fac_day[(session["faculty_id"], day)] -= session["duration"]
            fac_week[session["faculty_id"]] -= session["duration"]
            subj_day[(session["section_id"], subject_id, day)] -= 1
            sec_day[(session["section_id"], day)] -= 1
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
