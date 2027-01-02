# Timetable Algorithm Comparison

The project has three algorithm concepts, but only **two actual implementations** currently exist.

| Algorithm | Main logic | Strength | Weakness |
|---|---|---|---|
| **Basic brute force** | Tries timetable placements one by one, recursively, until it finds a valid schedule. | Simple and easy to understand. | Very slow because it explores many invalid combinations. |
| **Optimized brute force** | Still uses recursive search, but improves it with MRV, forward checking, domain ordering, failed-state caching, and backtracking. | Much faster than naive brute force for small/medium datasets. | Can still become exponentially slow for large or difficult datasets. |
| **CP-SAT** | Converts every possible `(class, faculty, day, period, room)` assignment into Boolean variables and lets OR-Tools solve the constraint model. | Best for complex constraints; uses presolve, conflict learning, parallel workers, and LNS. | Requires model construction and a larger dependency. |

## 1. Basic brute force

Conceptually:

```text
for every possible timetable:
    if timetable satisfies all constraints:
        return timetable
```

It does not intelligently identify the most difficult class first. It may spend time exploring many combinations that are obviously impossible.

There is no separate naive brute-force implementation currently in the repository. The old implementation was replaced by the optimized recursive solver.

## 2. Optimized brute force

Implemented in [`engine/solver.py`](../engine/solver.py).

Its main improvements are:

- **Backtracking**: undo a placement when it causes a conflict.
- **Minimum Remaining Values**: select the class with the fewest available placements first.
- **Forward checking**: reject a branch immediately if another class has no valid placement.
- **Failed-state caching**: remember impossible states.
- **Static domains**: precompute valid rooms, periods, and faculty availability.
- **Heuristic ordering**: prioritize labs, longer sessions, and larger sections.

Simplified flow:

```text
build all possible placements
select the most constrained class
try its best placement
if future classes become impossible:
    undo placement
    try another placement
```

This is still a Python recursive search, so difficult cases can eventually hit the time limit.

## 3. CP-SAT

Implemented in [`engine/cp_sat_solver.py`](../engine/cp_sat_solver.py).

It creates Boolean decision variables such as:

```text
x[class, faculty, day, period, room] = 1
```

Then it adds hard constraints:

- Each class must be scheduled exactly once.
- A faculty member cannot teach two classes at the same time.
- A room cannot host two classes at the same time.
- A section cannot attend two classes at the same time.
- Faculty availability must be respected.
- Faculty daily and weekly workload limits must be respected.
- Room capacity and lab requirements must be respected.

It also adds an optimization objective that prefers:

- Rooms in the same department.
- Rooms with less unused capacity.
- Earlier timetable days where appropriate.

The solver can then use:

- SAT conflict learning
- Presolve
- Parallel search
- Large Neighborhood Search
- Objective optimization

## Current project behavior

The frontend uses `cp-sat` by default.

The backend API and frontend use `cp-sat` for generation. The older recursive solver source remains in the repository as historical/reference code, but it is no longer used by the backend generation path.

The default algorithm is configured in [`backend/main.py`](../backend/main.py). The CP-SAT dependency is declared in [`backend/requirements.txt`](../backend/requirements.txt).
