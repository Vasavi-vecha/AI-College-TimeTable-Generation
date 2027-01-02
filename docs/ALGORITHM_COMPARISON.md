# Timetable Algorithm Comparison

The project iterated through five solver generations. Two remain implemented
today: the CP-SAT model and the greedy + repair engine (the default). The
older searches survive only in git history.

| Algorithm | Status | Main logic | Strength | Weakness |
|---|---|---|---|---|
| **Basic brute force** | historical (commit `d32313b`) | Recursive backtracking over day x period x room combinations for every session; faculty preassigned greedily before the search. | Simple, deterministic, produced the first full timetable. | Explores obviously impossible combinations; can hit the time budget on denser data. |
| **Optimized brute force** | reference code ([`engine/solver.py`](../engine/solver.py), commit `036e9b4`) | Same recursion plus MRV ordering, forward checking, failed-state caching and heuristic session ordering. | Much faster than the naive search on small/medium datasets. | Still exponential in the worst case; replaced as the production path. |
| **CP-SAT, option model** | removed (commit `79c0cf6`) | One Boolean per `(session, day, start)` option times one per eligible faculty and per suitable room. | Correct model, complete domains. | ~1.03M variables on the sample dataset; build plus presolve exhausted the budget and jobs ended `infeasible` with zero entries. |
| **CP-SAT, interval model** | current ([`engine/cp_sat_solver.py`](../engine/cp_sat_solver.py)) | Integer horizon with gaps at day boundaries and breaks; one interval per session; optional intervals per (session, candidate faculty/room) with `no_overlap`; linear caps and soft-cost objective. | 10x smaller model (~105k variables), exact same hard constraints. | Still spends its whole budget improving the objective at college scale, so it is selectable rather than default. |
| **Greedy + repair (anneal)** | current default ([`engine/anneal_solver.py`](../engine/anneal_solver.py)) | Labs-first, most-constrained-first first-fit construction; min-conflicts eviction repair with seeded restarts; bounded soft-cost polish sweeps. | Full 654-session dataset solved with zero violations in ~4 s; small verification ZIP in ~0.02 s. | Heuristic: no optimality proof, relies on the independent validator. |

## 1. Basic brute force (recovered from history)

The first engine solver, added with the initial engine package in commit
`d32313b` (`engine/solver.py`, ~166 lines) and labeled `brute-force` by the
backend of that era:

- `build_sessions()` split offerings into theory and practical blocks and
  preassigned each offering's instructor from the eligible pool (least weekly
  load first, within caps), so the search branched only over time and rooms.
- Sessions were ordered labs-first, larger sections first.
- `place(idx)` recursed depth-first: for each session it enumerated every
  `(day, start, room)` candidate filtered only by faculty/room availability
  and busy sets, took the first placement that kept section/faculty/room slots
  and daily/weekly faculty caps valid, and backtracked on dead ends.
- Candidate enumeration was recomputed from scratch at every node, with no
  ordering intelligence beyond a spread score; a time-budget exception ended
  the run as `infeasible_budget`.

Commit `036e9b4` ("optimized algorithm") rewrote exactly this file into the
current optimized backtracking core and relabeled the endpoint algorithm
from `brute-force` to `optimized-brute-force`.

## 2. Optimized brute force

Implemented in [`engine/solver.py`](../engine/solver.py). Improvements over
the naive core: precomputed static placement domains, MRV session selection,
forward checking, failed-state caching, deterministic tie-breaks, and runtime
stats (`attempts`, `backtracks`, `forward_checks`, `nodes`). It produced the
committed 654-entry `brute-force-v1` timetable that still sits in
`engine/output/` as a historical artifact. It remains valid reference code
but is no longer called by the backend.

## 3. CP-SAT (interval model)

Implemented in [`engine/cp_sat_solver.py`](../engine/cp_sat_solver.py).

Time is flattened into one integer horizon: each `(day, period)` becomes a
point, day boundaries and non-contiguous period steps get a gap of at least
two, so a multi-period block cannot cross a lunch break or a day edge by
construction. Each session is one integer `start` whose domain lists only
valid block starts, plus:

- one plain interval per session grouped into per-section `no_overlap`;
- one Boolean per `(session, eligible faculty)` and per
  `(session, suitable room)`, with optional intervals grouped into per-faculty
  and per-room `no_overlap`;
- faculty/room unavailability as enforced `start != value` constraints;
- daily and weekly faculty caps as linear sums over those Booleans;
- symmetry-breaking start orderings between interchangeable blocks of one
  offering;
- a soft-cost objective (room department mismatch, capacity slack, earlier
  days).

The earlier option-based CP-SAT model (one Boolean per
`(session, day, start, faculty)` and `... room`) was removed; the interval
model above is the single CP-SAT implementation.

## 4. Greedy + repair (default)

Implemented in [`engine/anneal_solver.py`](../engine/anneal_solver.py) and
selected through [`engine/dispatcher.py`](../engine/dispatcher.py):

1. Construction: labs first, most-constrained offerings first, first-fit
   placement into the cheapest feasible `(slot, faculty, room)` triple.
2. Repair: min-conflicts eviction inserts any failed session by displacing
   its blockers and re-queueing them; seeded restarts reshuffle the order if
   repair stalls.
3. Polish: bounded relocation sweeps reduce the same soft costs CP-SAT
   minimizes.

Hard-constraint semantics are shared with the CP-SAT engine (both use the
same session derivation), and every result still passes the independent
validator in [`engine/validate.py`](../engine/validate.py) before the backend
persists a timetable version.

## Current project behavior

- Default algorithm: `anneal` (`ENGINE_DEFAULT_ALGORITHM`, read by
  [`engine/dispatcher.py`](../engine/dispatcher.py)); the upload endpoint's
  automatic generation and `engine/cli.py` use the same default.
- `POST /api/timetable/generate?algorithm=anneal|cp-sat` selects either
  engine; the frontend exposes both in its Generation panel.
- Solver results map honestly to job statuses: budget or model failures
  (`model_build_timeout`, `timeout_or_unknown`, `model_invalid`) are stored as
  `failed`, while genuine constraint contradictions are stored as
  `infeasible`.
- Generated CSVs are written to `engine/output/timetable.csv`; the legacy
  `engine/output/brute_force_timetable.csv` remains only as a historical
  artifact of the optimized brute-force run.
