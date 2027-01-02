"""Greedy-construction + eviction-repair timetable solver.

This is the classic university-timetable heuristic stack, far less commonly
implemented than CP-SAT:

1. Construction: labs first, most-constrained offerings first, then greedy
   first-fit placement into the first feasible (slot, faculty, room) triple,
   with slots ordered by current section-day load and faculty ordered by
   remaining weekly capacity. This mirrors the approach that produced the
   committed reference timetable.
2. Repair: sessions that failed construction are inserted by evicting the
   entries blocking one feasible placement and re-queueing those entries
   (min-conflicts style). Seeded random restarts reshuffle the construction
   order when repair stalls.
3. Polish: bounded relocation sweeps move placed entries to cheaper
   slot/faculty/room triples, reducing the same soft costs CP-SAT minimized
   (room department mismatch, capacity slack, earlier days).

Hard-constraint semantics (section/faculty/room double booking, availability,
daily and weekly faculty caps, contiguous lab blocks, room suitability) match
the CP-SAT engine; the backend still runs the independent validator over the
result before persisting anything.
"""

import os
import random
import time
from collections import defaultdict

from engine.db_io import valid_block_starts
from engine.cp_sat_solver import _build_sessions

POLISH_FACULTY_LIMIT = 4
POLISH_ROOM_LIMIT = 6
POLISH_SWEEP_LIMIT = 4


class _State:
    """Mutable placement state with busy sets and workload bookkeeping."""

    def __init__(self, ins, sessions):
        self.ins = ins
        self.sessions = sessions
        self.entry_of = {}                 # session_id -> entry dict
        self.sec_busy = set()               # (day, period, section_id)
        self.fac_busy = set()               # (day, period, faculty_id)
        self.room_busy = set()              # (day, period, room_id)
        self.fac_day = defaultdict(int)
        self.fac_week = defaultdict(int)
        self.sec_day = defaultdict(int)
        self.room_by_id = {room["room_id"]: room for room in ins.rooms}

    def _periods(self, day, start, duration):
        return range(start, start + duration)

    def faculty_free(self, faculty_id, day, start, duration):
        ins = self.ins
        if self.fac_day[(faculty_id, day)] + duration > ins.cap_day[faculty_id]:
            return False
        if self.fac_week[faculty_id] + duration > ins.cap_week[faculty_id]:
            return False
        for period in self._periods(day, start, duration):
            if (day, period, faculty_id) in self.fac_busy:
                return False
            if (day, period) in ins.fac_unavail[faculty_id]:
                return False
        return True

    def can_place(self, session, day, start, faculty_id, room_id):
        duration = session["duration"]
        if not self.faculty_free(faculty_id, day, start, duration):
            return False
        for period in self._periods(day, start, duration):
            if (day, period, session["section_id"]) in self.sec_busy:
                return False
            if (day, period, room_id) in self.room_busy:
                return False
            if (day, period) in self.ins.room_unavail[room_id]:
                return False
        return True

    def add(self, session, day, start, faculty_id, room_id):
        duration = session["duration"]
        for period in self._periods(day, start, duration):
            self.sec_busy.add((day, period, session["section_id"]))
            self.fac_busy.add((day, period, faculty_id))
            self.room_busy.add((day, period, room_id))
        self.fac_day[(faculty_id, day)] += duration
        self.fac_week[faculty_id] += duration
        self.sec_day[(session["section_id"], day)] += 1
        self.entry_of[session["session_id"]] = {
            "session": session, "day": day, "start": start,
            "faculty_id": faculty_id, "room_id": room_id,
        }

    def remove(self, session_id):
        entry = self.entry_of.pop(session_id)
        session = entry["session"]
        day, start = entry["day"], entry["start"]
        faculty_id, room_id = entry["faculty_id"], entry["room_id"]
        duration = session["duration"]
        for period in self._periods(day, start, duration):
            self.sec_busy.discard((day, period, session["section_id"]))
            self.fac_busy.discard((day, period, faculty_id))
            self.room_busy.discard((day, period, room_id))
        self.fac_day[(faculty_id, day)] -= duration
        self.fac_week[faculty_id] -= duration
        self.sec_day[(session["section_id"], day)] -= 1
        return entry

    def blockers(self, session, day, start, faculty_id, room_id):
        """Placed session ids that occupy resources this placement needs."""
        duration = session["duration"]
        end = start + duration - 1
        blocked = set()
        for other_id, other in self.entry_of.items():
            if other_id == session["session_id"]:
                continue
            if other["day"] != day:
                continue
            other_end = other["start"] + other["session"]["duration"] - 1
            if other["start"] > end or other_end < start:
                continue
            if (other["session"]["section_id"] == session["section_id"]
                    or other["faculty_id"] == faculty_id
                    or other["room_id"] == room_id):
                blocked.add(other_id)
        return blocked


class _Domains:
    """Precomputed slots, faculty pools and room preferences per session kind."""

    def __init__(self, ins):
        self.ins = ins
        self._slots = {}
        self._rooms = {}
        self.faculty_pool = {}
        for subject_id, faculty_ids in ins.eligible.items():
            pool = [fid for fid in faculty_ids
                    if ins.cap_week.get(fid, 0) > 0 and ins.cap_day.get(fid, 0) > 0]
            self.faculty_pool[subject_id] = pool

    def slots(self, duration):
        if duration not in self._slots:
            listing = []
            for day_index, day in enumerate(self.ins.days):
                for start in sorted(valid_block_starts(self.ins, day, duration)):
                    listing.append((day_index, day, start))
            self._slots[duration] = listing
        return self._slots[duration]

    def rooms_for(self, session, section):
        key = (session["kind"], session["equipment"], section["strength"])
        if key not in self._rooms:
            suitable = []
            for room in self.ins.rooms:
                if session["kind"] == "lab":
                    if room["room_type"] != "lab" or room["equipment"] != session["equipment"]:
                        continue
                    if room["capacity"] < section["strength"]:
                        continue
                else:
                    if room["room_type"] != "classroom" or room["capacity"] < section["strength"]:
                        continue
                suitable.append(room)
            suitable.sort(key=lambda room: self._room_key(room, section))
            self._rooms[key] = suitable
        return self._rooms[key]

    @staticmethod
    def _room_key(room, section):
        mismatch = 10 if room["department_id"] != section["department_id"] else 0
        slack = max(0, room["capacity"] - section["strength"])
        return (mismatch, slack, room["room_id"])

    def feasible_structure(self, session):
        section = self.ins.sections[session["section_id"]]
        return (bool(self.slots(session["duration"]))
                and bool(self.faculty_pool.get(session["subject_id"]))
                and bool(self.rooms_for(session, section)))


def solve(ins, time_limit=None):
    """Return ``(entries, stats)`` from greedy + repair + polish search."""
    if time_limit is None:
        time_limit = float(os.environ.get("ENGINE_TIME_LIMIT", "300"))
    started = time.monotonic()
    deadline = started + time_limit
    rng = random.Random(int(os.environ.get("ENGINE_ANNEAL_SEED", "42")))

    sessions = _build_sessions(ins)
    domains = _Domains(ins)
    attempts = backtracks = restarts = sweeps = 0

    for session in sessions:
        if not domains.feasible_structure(session):
            return [], _stats(sessions, started, "infeasible",
                              attempts, backtracks, restarts, sweeps, None)

    def constrainedness(session):
        section = ins.sections[session["section_id"]]
        return (len(domains.faculty_pool.get(session["subject_id"], []))
                + len(domains.rooms_for(session, section)))

    def ordered_sessions(shuffle=False):
        listing = sorted(
            sessions,
            key=lambda s: (0 if s["kind"] == "lab" else 1, constrainedness(s),
                          s["section_id"], s["session_number"]),
        )
        if shuffle:
            head = [s for s in listing if s["kind"] == "lab"]
            tail = [s for s in listing if s["kind"] != "lab"]
            rng.shuffle(tail)
            listing = head + tail
        return listing

    def preferred_faculty(session):
        pool = domains.faculty_pool.get(session["subject_id"], [])
        return sorted(pool, key=lambda fid: (0, fid))

    state = _State(ins, sessions)

    def place(session):
        section = ins.sections[session["section_id"]]
        slots = domains.slots(session["duration"])
        slots = sorted(slots, key=lambda t: (
            state.sec_day[(session["section_id"], t[1])], t[0], t[2]))
        for _day_index, day, start in slots:
            for faculty_id in preferred_faculty(session):
                if not state.faculty_free(faculty_id, day, start, session["duration"]):
                    continue
                for room in domains.rooms_for(session, section):
                    if state.can_place(session, day, start, faculty_id, room["room_id"]):
                        state.add(session, day, start, faculty_id, room["room_id"])
                        return True
        return False

    def construct(order):
        unscheduled = []
        for session in order:
            if place(session):
                continue
            unscheduled.append(session)
        return unscheduled

    def evict_and_insert(session):
        section = ins.sections[session["section_id"]]
        duration = session["duration"]
        for _day_index, day, start in domains.slots(duration):
            for faculty_id in preferred_faculty(session):
                if any((day, period) in ins.fac_unavail[faculty_id]
                       for period in range(start, start + duration)):
                    continue
                for room in domains.rooms_for(session, section):
                    room_id = room["room_id"]
                    if any((day, period) in ins.room_unavail[room_id]
                           for period in range(start, start + duration)):
                        continue
                    blockers = state.blockers(session, day, start, faculty_id, room_id)
                    removed = [state.remove(sid) for sid in blockers]
                    if state.can_place(session, day, start, faculty_id, room_id):
                        state.add(session, day, start, faculty_id, room_id)
                        return blockers
                    for entry in removed:
                        state.add(entry["session"], entry["day"], entry["start"],
                                  entry["faculty_id"], entry["room_id"])
        return None

    unscheduled = construct(ordered_sessions())
    stalled = 0
    while unscheduled and time.monotonic() < deadline:
        progress = False
        still = []
        for session in unscheduled:
            attempts += 1
            blockers = evict_and_insert(session)
            if blockers is None:
                still.append(session)
                continue
            progress = True
            for sid in blockers:
                other = next(s for s in sessions if s["session_id"] == sid)
                if not place(other):
                    still.append(other)
        unscheduled = still
        if progress:
            stalled = 0
            continue
        stalled += 1
        backtracks += 1
        if stalled >= 2:
            restarts += 1
            state = _State(ins, sessions)
            unscheduled = construct(ordered_sessions(shuffle=True))
            stalled = 0

    soft_cost = None
    if not unscheduled:
        soft_cost, sweeps = _polish(ins, state, domains, sessions, deadline)

    entries = []
    for session in sessions:
        entry = state.entry_of.get(session["session_id"])
        if entry is None:
            continue
        entries.append({
            "section_id": session["section_id"],
            "subject_id": session["subject_id"],
            "faculty_id": entry["faculty_id"],
            "room_id": entry["room_id"],
            "day": entry["day"],
            "start_period": entry["start"],
            "end_period": entry["start"] + session["duration"] - 1,
            "duration": session["duration"],
            "session_type": session["kind"],
        })
    result = "feasible" if not unscheduled else "timeout_or_unknown"
    stats = _stats(sessions, started, result, attempts, backtracks,
                   restarts, sweeps, soft_cost)
    stats["entries"] = len(entries)
    return entries, stats


def _soft_cost(ins, session, day_index, room, section):
    cost = 10 if room["department_id"] != section["department_id"] else 0
    cost += max(0, room["capacity"] - section["strength"])
    cost += day_index
    return cost


def _polish(ins, state, domains, sessions, deadline):
    """Bounded relocation sweeps reducing soft cost while staying feasible."""
    saved = 0
    sweeps = 0
    day_index_of = {day: index for index, day in enumerate(ins.days)}
    order = sorted(sessions, key=lambda s: s["session_id"])
    improved = True
    while improved and sweeps < POLISH_SWEEP_LIMIT and time.monotonic() < deadline:
        improved = False
        sweeps += 1
        for session in order:
            if time.monotonic() >= deadline:
                break
            sid = session["session_id"]
            if sid not in state.entry_of:
                continue
            section = ins.sections[session["section_id"]]
            current = state.entry_of[sid]
            current_cost = _soft_cost(
                ins, session, day_index_of[current["day"]],
                state.room_by_id[current["room_id"]], section)
            state.remove(sid)
            best = None
            slots = sorted(domains.slots(session["duration"]),
                          key=lambda t: (t[0], t[2]))
            for day_index, day, start in slots:
                pool = sorted(domains.faculty_pool.get(session["subject_id"], []),
                              key=lambda fid: (state.fac_week[fid], fid))[:POLISH_FACULTY_LIMIT]
                placed_faculty = False
                for faculty_id in pool:
                    if not state.faculty_free(faculty_id, day, start, session["duration"]):
                        continue
                    for room in domains.rooms_for(session, section)[:POLISH_ROOM_LIMIT]:
                        if state.can_place(session, day, start, faculty_id, room["room_id"]):
                            cost = _soft_cost(ins, session, day_index, room, section)
                            if best is None or cost < best[0]:
                                best = (cost, day, start, faculty_id, room["room_id"])
                            placed_faculty = True
                            break
                    if placed_faculty:
                        break
            if best is not None and best[0] < current_cost:
                _cost, day, start, faculty_id, room_id = best
                state.add(session, day, start, faculty_id, room_id)
                saved += current_cost - best[0]
                improved = True
            else:
                state.add(session, current["day"], current["start"],
                          current["faculty_id"], current["room_id"])
    return saved, sweeps


def _stats(sessions, started, result, attempts, backtracks, restarts, sweeps, soft_cost):
    return {
        "sessions": len(sessions),
        "time_options": 0,
        "assignment_variables": 0,
        "attempts": attempts,
        "backtracks": backtracks,
        "nodes": restarts,
        "restarts": restarts,
        "polish_sweeps": sweeps,
        "soft_cost": soft_cost,
        "runtime_seconds": round(time.monotonic() - started, 3),
        "result": result,
        "entries": 0,
    }
