"""Independent hard-constraint validation of any timetable the solver emits.

The solver must never be trusted to validate itself: these checks read the
inputs and the produced entries the same way an auditor would (requirements
PDF section 4.5). Every violation is returned as a human-readable string.
"""

from collections import defaultdict

from engine.db_io import valid_block_starts


def validate(ins, entries):
    v = []
    if not entries:
        v.append("no entries to validate: timetable generation produced no schedule")
        return v

    sec_slot, fac_slot, room_slot = defaultdict(list), defaultdict(list), defaultdict(list)
    for e in entries:
        for p in range(e["start_period"], e["end_period"] + 1):
            sec_slot[(e["section_id"], e["day"], p)].append(e)
            fac_slot[(e["faculty_id"], e["day"], p)].append(e)
            room_slot[(e["room_id"], e["day"], p)].append(e)
    for kind, slots in (("section", sec_slot), ("faculty", fac_slot), ("room", room_slot)):
        for key, rows in slots.items():
            if len(rows) > 1:
                v.append(f"{kind} double booking at {key} by entries "
                         f"{[r.get('entry_id', i) for i, r in enumerate(rows)]}")

    covered = defaultdict(int)
    for e in entries:
        covered[(e["subject_id"], e["section_id"])] += e["duration"]
    for off in ins.offerings:
        need = off["theory_hours"] + off["practical_hours"]
        got = covered.get((off["subject_id"], off["section_id"]), 0)
        if got != need:
            v.append(f"coverage mismatch subject {off['subject_id']} section {off['section_id']}: "
                     f"scheduled {got} of required {need}")
    extra = set(covered) - {(o["subject_id"], o["section_id"]) for o in ins.offerings}
    for key in extra:
        v.append(f"entry references unknown offering {key}")

    room_by_id = {r["room_id"]: r for r in ins.rooms}
    fac_day, fac_week = defaultdict(int), defaultdict(int)
    for e in entries:
        sec = ins.sections[e["section_id"]]
        room = room_by_id[e["room_id"]]
        if e["session_type"] == "lab":
            lab = ins.lab_req.get(e["subject_id"])
            if not lab or room["room_type"] != "lab" or room["equipment"] != lab["equipment"]:
                v.append(f"lab suitability violation entry {e.get('entry_id')}: room {room['room_id']}")
            if e["start_period"] not in valid_block_starts(ins, e["day"], e["duration"]):
                v.append(f"lab block not contiguous/valid entry {e.get('entry_id')} on {e['day']}")
        else:
            if room["room_type"] != "classroom":
                v.append(f"theory session in non-classroom entry {e.get('entry_id')}")
        if room["capacity"] < sec["strength"]:
            v.append(f"room capacity violation entry {e.get('entry_id')}: room {room['room_id']}")
        if e["faculty_id"] not in ins.eligible.get(e["subject_id"], []):
            v.append(f"faculty {e['faculty_id']} not eligible for subject {e['subject_id']}")
        for p in range(e["start_period"], e["end_period"] + 1):
            if (e["day"], p) in ins.fac_unavail[e["faculty_id"]]:
                v.append(f"faculty unavailable overlap entry {e.get('entry_id')}")
            if (e["day"], p) in ins.room_unavail[e["room_id"]]:
                v.append(f"room unavailable overlap entry {e.get('entry_id')}")
        if e["end_period"] > ins.max_period_by_day[e["day"]]:
            v.append(f"session outside working periods entry {e.get('entry_id')}")
        fac_day[(e["faculty_id"], e["day"])] += e["duration"]
        fac_week[e["faculty_id"]] += e["duration"]

    for (fid, _d), load in fac_day.items():
        if load > ins.cap_day.get(fid, 0):
            v.append(f"daily workload cap exceeded for faculty {fid}: {load}")
    for fid, load in fac_week.items():
        if load > ins.cap_week.get(fid, 0):
            v.append(f"weekly workload cap exceeded for faculty {fid}: {load}")

    return v
