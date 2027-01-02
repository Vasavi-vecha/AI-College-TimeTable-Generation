"""Temp: verify the small dataset against both solver engines."""
import csv, collections, datetime, sys, types

psycopg = types.ModuleType('psycopg')
json_mod = types.ModuleType('psycopg.types.json')
class Jsonb:
    def __init__(self, v): self.v = v
json_mod.Jsonb = Jsonb
types_mod = types.ModuleType('psycopg.types')
types_mod.json = json_mod
psycopg.types = types_mod
sys.modules['psycopg'] = psycopg
sys.modules['psycopg.types'] = types_mod
sys.modules['psycopg.types.json'] = json_mod

from engine.db_io import Inputs

D = 'datasets/verification/small-v1/'

def rows(name):
    with open(D + name, newline='', encoding='utf-8-sig') as fh:
        return list(csv.DictReader(fh))

ins = Inputs()
per = rows('periods.csv')
by_day = collections.OrderedDict()
for r in per:
    by_day.setdefault(r['day'], []).append(
        (int(r['period_number']),
         datetime.time.fromisoformat(r['start_time']),
         datetime.time.fromisoformat(r['end_time'])))
for day, items in by_day.items():
    items.sort()
    ins.days.append(day)
    ins.periods_by_day[day] = [n for n, _s, _e in items]
    ins.max_period_by_day[day] = items[-1][0]
    nxt = set()
    for (n1, s1, e1), (n2, s2, e2) in zip(items, items[1:]):
        if n2 == n1 + 1 and (s2.hour * 60 + s2.minute) - (e1.hour * 60 + e1.minute) <= 10:
            nxt.add(n1)
    ins.contiguous_next[day] = nxt

for r in rows('sections.csv'):
    ins.sections[int(r['section_id'])] = {
        'department_id': int(r['department_id']),
        'strength': int(r['strength']), 'label': r['section_label']}
for r in rows('subjects.csv'):
    ins.subjects[int(r['subject_id'])] = {
        'department_id': int(r['department_id']),
        'has_lab': bool(int(r['has_lab'])), 'name': r['subject_name']}
for r in rows('subject_requirements.csv'):
    ins.offerings.append({
        'section_id': int(r['section_id']), 'subject_id': int(r['subject_id']),
        'faculty_id': None,
        'weekly_hours': int(r['theory_hours']) + int(r['practical_hours']),
        'theory_hours': int(r['theory_hours']),
        'practical_hours': int(r['practical_hours']),
        'theory_len': int(r['theory_session_duration'] or 1),
        'practical_len': int(r['practical_session_duration'] or 0)})
for r in rows('faculty_subjects.csv'):
    ins.eligible[int(r['subject_id'])].append(int(r['faculty_id']))
for r in rows('faculty_workload.csv'):
    ins.cap_day[int(r['faculty_id'])] = int(r['max_daily_hours'])
    ins.cap_week[int(r['faculty_id'])] = int(r['max_weekly_hours'])
for r in rows('faculty_availability.csv'):
    for p in (r['unavailable_periods'] or '').split(','):
        p = p.strip()
        if p:
            ins.fac_unavail[int(r['faculty_id'])].add((r['day'], int(p)))
for r in rows('rooms.csv'):
    ins.rooms.append({'room_id': int(r['room_id']), 'name': r['room_name'],
                      'room_type': r['room_type'], 'capacity': int(r['capacity']),
                      'equipment': r['equipment'] or '',
                      'department_id': int(r['department_id'])})
for r in rows('room_availability.csv'):
    for p in (r['unavailable_periods'] or '').split(','):
        p = p.strip()
        if p:
            ins.room_unavail[int(r['room_id'])].add((r['day'], int(p)))
for r in rows('lab_requirements.csv'):
    ins.lab_req[int(r['subject_id'])] = {
        'consecutive': int(r['consecutive_periods']),
        'equipment': r['required_equipment']}

from engine import anneal_solver, cp_sat_solver, validate

for label, solver in (('anneal', anneal_solver), ('cp-sat', cp_sat_solver)):
    entries, stats = solver.solve(ins, time_limit=60.0)
    violations = validate.validate(ins, entries)
    print(label, '->', {k: stats[k] for k in
                        ('sessions', 'entries', 'result', 'runtime_seconds')},
          'violations:', len(violations))
    for v in violations[:5]:
        print('   -', v)
