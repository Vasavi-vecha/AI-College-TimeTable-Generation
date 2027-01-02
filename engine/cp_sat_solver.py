"""CP-SAT timetable solver using a horizon + optional-interval model.

Model shape (keeps complete faculty/room domains, no dataset trimming):

* Time is flattened into one integer horizon. Each (day, period) becomes a
  horizon point; day boundaries and non-contiguous period steps (breaks) get
  a >=2 gap so a multi-period block can never cross them. A session is one
  interval whose start domain lists only the horizon points where its block
  fits contiguously.
* Faculty and room choices are one Boolean per (session, candidate). The
  section no-overlap uses plain intervals; faculty and room no-overlap use
  optional intervals guarded by those Booleans. That is O(sessions x
  candidates) variables instead of O(sessions x days x starts x candidates).
* Availability, workload caps and the objective are linear over the same
  selection Booleans plus small per-session day Booleans.
"""

import os
import time
from collections import defaultdict

from ortools.sat.python import cp_model

from engine.db_io import valid_block_starts


def _build_sessions(ins):
    """Split every offering into blocks; leftover hours become short blocks.

    Hours are never dropped: after the full ``hours // duration`` blocks any
    remainder is scheduled as one shorter block so weekly coverage is exact.
    """
    sessions = []
    for offering_index, offering in enumerate(ins.offerings):
        lab = ins.lab_req.get(offering["subject_id"])
        practical_len = offering["practical_len"] or (lab["consecutive"] if lab else 0)
        theory_len = offering["theory_len"] or 1

        for kind, hours, duration, equipment in (
            ("theory", offering["theory_hours"] or 0, theory_len, ""),
            ("lab", offering["practical_hours"] or 0, practical_len,
             lab["equipment"] if lab else ""),
        ):
            if hours <= 0:
                continue
            if duration:
                full_blocks, remainder = divmod(hours, duration)
                for session_number in range(full_blocks):
                    sessions.append({
                        "session_id": len(sessions),
                        "offering": offering_index,
                        "section_id": offering["section_id"],
                        "subject_id": offering["subject_id"],
                        "kind": kind,
                        "duration": duration,
                        "equipment": equipment,
                        "session_number": session_number,
                    })
                if remainder:
                    sessions.append({
                        "session_id": len(sessions),
                        "offering": offering_index,
                        "section_id": offering["section_id"],
                        "subject_id": offering["subject_id"],
                        "kind": kind,
                        "duration": remainder,
                        "equipment": equipment,
                        "session_number": full_blocks,
                    })
            else:
                # No block size known: schedule hour by hour so coverage holds.
                for session_number in range(hours):
                    sessions.append({
                        "session_id": len(sessions),
                        "offering": offering_index,
                        "section_id": offering["section_id"],
                        "subject_id": offering["subject_id"],
                        "kind": kind,
                        "duration": 1,
                        "equipment": equipment,
                        "session_number": session_number,
                    })
    return sessions


def _build_horizon(ins):
    """Map (day, period) to integer horizon points with gaps at breaks."""
    position = {}
    day_bounds = {}
    cursor = 0
    for day in ins.days:
        periods = ins.periods_by_day.get(day) or []
        if not periods:
            day_bounds[day] = None
            continue
        first_pos = last_pos = None
        previous = None
        for period in periods:
            if previous is None:
                cursor += 2
            elif period == previous + 1 and previous in ins.contiguous_next[day]:
                cursor += 1
            else:
                cursor += 2
            position[(day, period)] = cursor
            last_pos = cursor
            if first_pos is None:
                first_pos = cursor
            previous = period
        day_bounds[day] = (first_pos, last_pos)
    return position, day_bounds


def _start_domain(ins, position, duration):
    """Horizon start points where a block of ``duration`` periods fits."""
    starts = {}
    for day in ins.days:
        for period in valid_block_starts(ins, day, duration):
            point = position.get((day, period))
            if point is not None:
                starts[point] = (day, period)
    return starts


def _suitable_rooms(ins, session, section):
    rooms = []
    for room in ins.rooms:
        if session["kind"] == "lab":
            if room["room_type"] != "lab" or room["equipment"] != session["equipment"]:
                continue
            if room["capacity"] < section["strength"]:
                continue
        else:
            if room["room_type"] != "classroom" or room["capacity"] < section["strength"]:
                continue
        rooms.append(room)
    return rooms


def solve(ins, time_limit=None):
    """Return ``(entries, stats)`` using CP-SAT and an interval model."""
    if time_limit is None:
        time_limit = float(os.environ.get("ENGINE_TIME_LIMIT", "300"))

    started = time.monotonic()
    deadline = started + time_limit
    sessions = _build_sessions(ins)
    position, day_bounds = _build_horizon(ins)
    domain_cache = {}

    def domain_for(duration):
        if duration not in domain_cache:
            domain_cache[duration] = _start_domain(ins, position, duration)
        return domain_cache[duration]

    model = cp_model.CpModel()

    section_intervals = defaultdict(list)
    faculty_intervals = defaultdict(list)
    room_intervals = defaultdict(list)
    weekly_terms = defaultdict(list)
    daily_terms = defaultdict(list)

    start_vars = {}
    faculty_lits = {}
    room_lits = {}
    day_lits = {}

    for session in sessions:
        if time.monotonic() > deadline:
            return [], _stats(len(sessions), started, "model_build_timeout")

        section = ins.sections[session["section_id"]]
        domain = domain_for(session["duration"])
        if not domain:
            return [], _stats(len(sessions), started, "infeasible")
        values = sorted(domain)
        start = model.new_int_var_from_domain(
            cp_model.Domain.from_values(values), f"s{session['session_id']}_start")
        start_vars[session["session_id"]] = start

        eligible = [
            faculty_id for faculty_id in ins.eligible.get(session["subject_id"], [])
            if ins.cap_week.get(faculty_id, 0) > 0 and ins.cap_day.get(faculty_id, 0) > 0
        ]
        if not eligible:
            return [], _stats(len(sessions), started, "infeasible")
        rooms = _suitable_rooms(ins, session, section)
        if not rooms:
            return [], _stats(len(sessions), started, "infeasible")

        # day selection (used for the objective and daily workload caps)
        day_vars = {}
        for day_index, day in enumerate(ins.days):
            bounds = day_bounds.get(day)
            if bounds is None:
                continue
            day_lit = model.new_bool_var(f"s{session['session_id']}_d{day_index}")
            day_vars[day] = (day_index, day_lit)
            model.add(start >= bounds[0]).only_enforce_if(day_lit)
            model.add(start <= bounds[1]).only_enforce_if(day_lit)
        if day_vars:
            model.add_exactly_one([lit for _index, lit in day_vars.values()])
        day_lits[session["session_id"]] = day_vars

        duration = session["duration"]
        interval = model.new_interval_var(
            start, duration, start + duration, f"s{session['session_id']}_iv")
        section_intervals[session["section_id"]].append(interval)

        session_faculty = {}
        for faculty_id in eligible:
            lit = model.new_bool_var(f"s{session['session_id']}_f{faculty_id}")
            session_faculty[faculty_id] = lit
            optional = model.new_optional_interval_var(
                start, duration, start + duration, lit,
                f"s{session['session_id']}_f{faculty_id}_iv")
            faculty_intervals[faculty_id].append(optional)
            weekly_terms[faculty_id].append((lit, duration))

            # faculty unavailability forbids starts whose block covers the slot
            for day, period in ins.fac_unavail.get(faculty_id, ()):
                blocked = position.get((day, period))
                if blocked is None:
                    continue
                for value in values:
                    if blocked - duration + 1 <= value <= blocked:
                        model.add(start != value).only_enforce_if(lit)

            for day, (_day_index, day_lit) in day_vars.items():
                both = model.new_bool_var(
                    f"s{session['session_id']}_f{faculty_id}_{day}")
                model.add_implication(both, lit)
                model.add_implication(both, day_lit)
                model.add_bool_or([lit.Not(), day_lit.Not(), both])
                daily_terms[(faculty_id, day)].append((both, duration))
        if session_faculty:
            model.add_exactly_one(session_faculty.values())
        faculty_lits[session["session_id"]] = session_faculty

        session_rooms = {}
        for room in rooms:
            lit = model.new_bool_var(f"s{session['session_id']}_r{room['room_id']}")
            session_rooms[room["room_id"]] = lit
            optional = model.new_optional_interval_var(
                start, duration, start + duration, lit,
                f"s{session['session_id']}_r{room['room_id']}_iv")
            room_intervals[room["room_id"]].append(optional)

            for day, period in ins.room_unavail.get(room["room_id"], ()):
                blocked = position.get((day, period))
                if blocked is None:
                    continue
                for value in values:
                    if blocked - duration + 1 <= value <= blocked:
                        model.add(start != value).only_enforce_if(lit)
        if session_rooms:
            model.add_exactly_one(session_rooms.values())
        room_lits[session["session_id"]] = session_rooms

    # symmetry breaking between interchangeable blocks of one offering
    groups = defaultdict(list)
    for session in sessions:
        groups[(session["offering"], session["kind"], session["duration"])].append(session)
    for members in groups.values():
        members.sort(key=lambda s: s["session_number"])
        for previous, current in zip(members, members[1:]):
            model.add(start_vars[previous["session_id"]] <= start_vars[current["session_id"]])

    for intervals in section_intervals.values():
        model.add_no_overlap(intervals)
    for intervals in faculty_intervals.values():
        if len(intervals) > 1:
            model.add_no_overlap(intervals)
    for intervals in room_intervals.values():
        if len(intervals) > 1:
            model.add_no_overlap(intervals)
    for faculty_id, terms in weekly_terms.items():
        model.add(sum(d * lit for lit, d in terms) <= ins.cap_week[faculty_id])
    for (faculty_id, _day), terms in daily_terms.items():
        model.add(sum(d * lit for lit, d in terms) <= ins.cap_day[faculty_id])

    objective_terms = []
    for session in sessions:
        section = ins.sections[session["section_id"]]
        for room_id, lit in room_lits[session["session_id"]].items():
            room = next(r for r in ins.rooms if r["room_id"] == room_id)
            cost = 10 if room["department_id"] != section["department_id"] else 0
            cost += max(0, room["capacity"] - section["strength"])
            objective_terms.append(cost * lit)
        for _day, (day_index, day_lit) in day_lits[session["session_id"]].items():
            objective_terms.append(day_index * day_lit)
    model.minimize(sum(objective_terms))

    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = max(1, deadline - time.monotonic())
    solver.parameters.num_search_workers = max(1, int(os.environ.get("ENGINE_CP_SAT_WORKERS", "8")))
    solver.parameters.log_search_progress = False
    status = solver.solve(model)
    feasible = status in (cp_model.OPTIMAL, cp_model.FEASIBLE)

    entries = []
    if feasible:
        for session in sessions:
            sid = session["session_id"]
            start_value = int(solver.value(start_vars[sid]))
            domain = domain_for(session["duration"])
            day, period = domain[start_value]
            faculty_id = next(
                fid for fid, lit in faculty_lits[sid].items() if solver.boolean_value(lit))
            room_id = next(
                rid for rid, lit in room_lits[sid].items() if solver.boolean_value(lit))
            entries.append({
                "section_id": session["section_id"],
                "subject_id": session["subject_id"],
                "faculty_id": faculty_id,
                "room_id": room_id,
                "day": day,
                "start_period": period,
                "end_period": period + session["duration"] - 1,
                "duration": session["duration"],
                "session_type": session["kind"],
            })

    status_name = {
        cp_model.OPTIMAL: "optimal",
        cp_model.FEASIBLE: "feasible",
        cp_model.INFEASIBLE: "infeasible",
        cp_model.UNKNOWN: "timeout_or_unknown",
        cp_model.MODEL_INVALID: "model_invalid",
    }.get(status, str(status))
    stats = _stats(len(sessions), started, status_name)
    stats.update({
        "entries": len(entries),
        "variables": len(model.proto.variables),
        "objective": solver.objective_value if feasible else None,
        "best_bound": solver.best_objective_bound if feasible else None,
    })
    return entries, stats


def _stats(sessions, started, result):
    return {
        "sessions": sessions,
        "time_options": 0,
        "assignment_variables": 0,
        "attempts": 0,
        "backtracks": 0,
        "nodes": 0,
        "runtime_seconds": round(time.monotonic() - started, 3),
        "result": result,
        "entries": 0,
    }
