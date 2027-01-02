"""CP-SAT timetable solver.

This models each possible (session, faculty, day, period block, room) placement
as a Boolean decision.  OR-Tools CP-SAT then uses presolve, conflict learning,
parallel search, and large-neighborhood search to find a feasible schedule
without the exponential Python recursion used by the legacy solver.
"""

import os
import time
from collections import defaultdict

from ortools.sat.python import cp_model

from engine.db_io import valid_block_starts


def _build_sessions(ins):
    sessions = []
    for offering_index, offering in enumerate(ins.offerings):
        lab = ins.lab_req.get(offering["subject_id"])
        practical_len = offering["practical_len"] or (lab["consecutive"] if lab else 0)
        theory_len = offering["theory_len"] or 1

        for kind, hours, duration in (
            ("theory", offering["theory_hours"], theory_len),
            ("lab", offering["practical_hours"], practical_len),
        ):
            if not duration:
                continue
            for session_number in range(hours // duration):
                sessions.append({
                    "session_id": len(sessions),
                    "offering": offering_index,
                    "section_id": offering["section_id"],
                    "subject_id": offering["subject_id"],
                    "kind": kind,
                    "duration": duration,
                    "equipment": lab["equipment"] if lab and kind == "lab" else "",
                    "session_number": session_number,
                })
    return sessions


def solve(ins, time_limit=None):
    """Return ``(entries, stats)`` using CP-SAT and parallel search."""
    if time_limit is None:
        time_limit = float(os.environ.get("ENGINE_TIME_LIMIT", "300"))

    started = time.monotonic()
    sessions = _build_sessions(ins)
    model = cp_model.CpModel()
    candidates = []
    by_session = defaultdict(list)
    by_section_slot = defaultdict(list)
    by_faculty_slot = defaultdict(list)
    by_room_slot = defaultdict(list)
    faculty_work = defaultdict(list)
    faculty_day_work = defaultdict(list)
    objective_terms = []
    for session in sessions:
        section = ins.sections[session["section_id"]]
        eligible = ins.eligible.get(session["subject_id"], [])
        for faculty_id in eligible:
            if ins.cap_week.get(faculty_id, 0) <= 0:
                continue
            for day_index, day in enumerate(ins.days):
                for start in sorted(valid_block_starts(ins, day, session["duration"])):
                    periods = tuple(range(start, start + session["duration"]))
                    if any((day, period) in ins.fac_unavail[faculty_id] for period in periods):
                        continue
                    for room in ins.rooms:
                        if session["kind"] == "lab":
                            if room["room_type"] != "lab" or room["equipment"] != session["equipment"]:
                                continue
                        elif room["room_type"] != "classroom" or room["capacity"] < section["strength"]:
                            continue
                        if any((day, period) in ins.room_unavail[room["room_id"]] for period in periods):
                            continue

                        variable = model.new_bool_var(
                            f"s{session['session_id']}_f{faculty_id}_{day}_{start}_r{room['room_id']}"
                        )
                        candidate = (variable, session, faculty_id, day, day_index, start, periods, room)
                        candidates.append(candidate)
                        by_session[session["session_id"]].append(variable)
                        for period in periods:
                            by_section_slot[(session["section_id"], day, period)].append(variable)
                            by_faculty_slot[(faculty_id, day, period)].append(variable)
                            by_room_slot[(room["room_id"], day, period)].append(variable)
                        faculty_work[faculty_id].append((variable, session["duration"]))
                        faculty_day_work[(faculty_id, day)].append((variable, session["duration"]))

                        # Prefer rooms near the section's department and avoid
                        # wasting large rooms. This is a small objective; all
                        # feasibility rules remain hard constraints.
                        cost = (10 if room["department_id"] != section["department_id"] else 0)
                        cost += max(0, room["capacity"] - section["strength"])
                        cost += day_index
                        objective_terms.append(cost * variable)

    stats = {
        "sessions": len(sessions),
        "candidates": len(candidates),
        "attempts": 0,
        "backtracks": 0,
        "nodes": 0,
    }
    if any(not by_session[session["session_id"]] for session in sessions):
        stats.update({"runtime_seconds": round(time.monotonic() - started, 3), "result": "infeasible", "entries": 0})
        return [], stats

    for variables in by_session.values():
        model.add_exactly_one(variables)
    for variables in (*by_section_slot.values(), *by_faculty_slot.values(), *by_room_slot.values()):
        model.add_at_most_one(variables)
    for faculty_id, terms in faculty_work.items():
        model.add(sum(duration * variable for variable, duration in terms) <= ins.cap_week[faculty_id])
    for (faculty_id, day), terms in faculty_day_work.items():
        model.add(sum(duration * variable for variable, duration in terms) <= ins.cap_day[faculty_id])
    model.minimize(sum(objective_terms))

    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = time_limit
    solver.parameters.num_search_workers = max(1, int(os.environ.get("ENGINE_CP_SAT_WORKERS", "8")))
    solver.parameters.log_search_progress = False
    status = solver.solve(model)
    feasible = status in (cp_model.OPTIMAL, cp_model.FEASIBLE)
    entries = []
    if feasible:
        for variable, session, faculty_id, day, _day_index, start, _periods, room in candidates:
            if solver.boolean_value(variable):
                entries.append({
                    "section_id": session["section_id"],
                    "subject_id": session["subject_id"],
                    "faculty_id": faculty_id,
                    "room_id": room["room_id"],
                    "day": day,
                    "start_period": start,
                    "end_period": start + session["duration"] - 1,
                    "duration": session["duration"],
                    "session_type": session["kind"],
                })

    status_name = {
        cp_model.OPTIMAL: "optimal",
        cp_model.FEASIBLE: "feasible",
        cp_model.INFEASIBLE: "infeasible",
        cp_model.UNKNOWN: "unknown",
        cp_model.MODEL_INVALID: "model_invalid",
    }.get(status, str(status))
    stats.update({
        "runtime_seconds": round(time.monotonic() - started, 3),
        "result": status_name,
        "entries": len(entries),
        "objective": solver.objective_value if feasible else None,
        "best_bound": solver.best_objective_bound if feasible else None,
    })
    return entries, stats
