# AI-Powered College-Wide Faculty Timetable Generation Agent

Timetable management application for administrators and coordinators: one college-wide
master timetable, natural-language requirement capture, hard-constraint validation,
soft-constraint optimization (OR-Tools CP-SAT), faculty/section/department/room views,
rescheduling, versioning and export. Full requirements live in
`docs/AI_College_Timetable_Generation_Project_Requirements.pdf`
(text extract: `docs/requirements_extract.txt`).

For complete first-time Windows setup instructions, see
[`docs/SETUP_FOR_NEW_PC.md`](docs/SETUP_FOR_NEW_PC.md).

## Repository layout

```
timetable-agent/
  backend/                  FastAPI app, REST APIs, validation services   (Member 3)
  agent/                    LLM requirement extraction with Pydantic     (Member 3)
  engine/                   OR-Tools CP-SAT scheduling engine              (Member 2)
  frontend/                 React + TypeScript dashboard and views         (Member 4)
  infra/db/init/            01_schema.sql, runs on first Postgres boot
  infra/db/loader/          containerized CSV loader for the datasets
  datasets/institutional/   generated sample data (record_source=generated-v1)
  datasets/raw/purdue-c8/   untouched benchmark source (pu-fal07-c8.zip)
  datasets/processed/      benchmark CSVs after conversion               (Member 1)
  scripts/                  dataset generation and utility scripts
  docs/                     requirements PDF, text extract
  docker-compose.yml        db + loader (+ adminer under the tools profile)
```

Data provenance rule: every row carries `record_source`. Sample data is
`generated-v1`, benchmark data will get its own tag (for example `c8-pu-fal07`),
and any future real institutional data must stay separate and access-restricted.
The generated sample data describes no real institution or person.

## Quick start (Postgres + datasets)

Prerequirements: Docker Desktop (or any Docker Engine with Compose v2+) and Git.

```powershell
git clone <repo-url> timetable-agent
cd timetable-agent
Copy-Item .env.example .env        # then set POSTGRES_PASSWORD
docker compose up -d db            # schema is created on first boot
docker compose run --rm loader     # loads every CSV, prints row-count checks
```

Connect from any client (psql, DBeaver, pgAdmin, the backend service):

* host `localhost`, port from `POSTGRES_PORT` in `.env` (the new-PC guide uses `5433`)
* database/user/password exactly as in `.env`

Inside the Docker network the host name is `db`, which is what the backend,
engine and agent services will use when they join `docker-compose.yml`.

Optional web UI for the database:

```powershell
docker compose --profile tools up -d adminer   # http://localhost:8080
```

Useful commands:

```powershell
docker compose ps
docker compose logs db
docker compose exec db psql -U timetable -d timetable -c "\dt"
docker compose run --rm loader      # safe to rerun; truncates then reloads
docker compose down                 # add -v to also wipe the data volume
```

Notes on behavior:

* `01_schema.sql` runs only when the Postgres data volume is empty. To apply
  schema changes afterwards, extend the SQL (and later Alembic migrations from
  the backend) and recreate: `docker compose down -v` then bring the stack up.
* The loader is idempotent: it truncates its target tables and reloads from the
  CSVs, so the database always mirrors `datasets/institutional/`.
* `reference_timetable.csv` is stored as `timetable_versions` row
  `reference-generated-v1` with status `reference`. It is a known-feasible
  baseline for solver warm starts and benchmarking, never an approved schedule;
  `subject_requirements` remains the source of truth for what must be scheduled.

## Regenerating the sample datasets

```powershell
python scripts/generate_institutional_data.py   # deterministic, seed 42
docker compose run --rm loader                   # reload after regeneration
```

The generator rebuilds all CSVs from one relational model, proves feasibility by
constructing and validating a reference timetable, and prints a summary that is
also written to `datasets/institutional/validation_summary.txt`.

## Team workflow (Git and GitHub)

The repository is the single shared access point: everyone clones it, everyone
runs the same Compose stack, and the database schema plus seed data travel as
committed files, so any teammate reproduces an identical local Postgres.

Branching:

* `main` is protected: require pull requests and passing checks before merge.
* Each member works on short-lived branches named after the module:
  `member1/data-pipeline`, `member2/solver-model`, `member3/api-agent`,
  `member4/frontend-views`, plus shared branches like `chore/schema`.
* Agree on schema/API changes in a PR before parallel implementation (the
  requirements doc calls this out explicitly for week 1).

Day-to-day:

```powershell
git switch main; git pull
git switch -c member2/solver-model
# ... work ...
git add .; git commit -m "solver: model hard constraints"
git push -u origin member2/solver-model
# open a pull request on GitHub, request a review, merge after approval
```

Ownership map (from the requirements document):

| Member | Area | Primary paths |
|---|---|---|
| 1 | data engineering and database | `datasets/`, `infra/db/`, `scripts/` |
| 2 | scheduling engine | `engine/` |
| 3 | backend API and AI agent | `backend/`, `agent/` |
| 4 | frontend and integration | `frontend/` |

Shared-database conventions:

* Schema changes go through pull requests touching `infra/db/init/01_schema.sql`
  (and later Alembic migrations); never edit a running database by hand.
* New dataset files are added under `datasets/`, never emailed or attached in
  chat, so the loader stays the one path into Postgres.
* `.env` holds local secrets only and is git-ignored; share nothing secret in
  the repository. When a hosted shared database is introduced later, put its
  credentials in GitHub environment secrets, not in files.

## Roadmap hooks

The four-week plan from the requirements document maps onto this layout:
week 1 data foundation (this setup), week 2 solver with hard constraints and
validation endpoints, week 3 AI requirement agent plus dashboard, week 4
optimization, rescheduling, exports, benchmarks and final integration.
