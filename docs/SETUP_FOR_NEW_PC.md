# College Timetable Generation — Complete Setup Guide

This guide is for a person who has a fresh PC with Git, Docker Desktop, and PostgreSQL installed and has just cloned this repository.

The project runs PostgreSQL inside Docker. A separate local PostgreSQL installation is **not required** for the application, but it may remain installed.

The commands below are written for **Windows Command Prompt (`cmd.exe`)**.

---

## 1. Install the required software

Install these applications if they are not already installed:

1. **Git**
2. **Docker Desktop for Windows**
3. **PostgreSQL** — optional for this Docker setup; the project uses a PostgreSQL Docker container

After installing Docker Desktop:

1. Open Docker Desktop.
2. Wait until Docker Desktop shows that the Docker engine is running.

Verify the installations in Command Prompt:

```cmd
git --version
docker --version
docker compose version
```

If any command is not recognized, close and reopen Command Prompt after installing the required software.

---

## 2. Clone the repository

Replace `<REPOSITORY_URL>` with the actual Git repository URL:

```cmd
cd /d C:\Projects
git clone <REPOSITORY_URL> AI-College-TimeTable-Generation
cd /d C:\Projects\AI-College-TimeTable-Generation
```

If the repository has already been cloned:

```cmd
cd /d C:\Projects\AI-College-TimeTable-Generation
git pull
```

---

## 3. Create the project configuration file

Create a file named `.env` in the project root:

```cmd
notepad .env
```

Paste the following contents into Notepad and save the file:

```env
POSTGRES_USER=timetable
POSTGRES_PASSWORD=3057
POSTGRES_DB=timetable
POSTGRES_PORT=5433
```

The password can be changed. Do not use spaces around the `=` signs.

`POSTGRES_PORT=5433` is used to avoid conflicts with a locally installed PostgreSQL service that may already use port `5432`.

The `.env` file is ignored by Git and should not be committed.

---

## 4. Start the PostgreSQL Docker container

From the repository root, run:

```cmd
docker compose up -d db
```

Check that the database is running and healthy:

```cmd
docker compose ps
```

The `timetable-db` container should show a running/healthy status.

If it is still starting, wait a few seconds and run `docker compose ps` again.

---

## 5. Load the timetable datasets

The loader imports the CSV files from [datasets/institutional](../datasets/institutional) into PostgreSQL.

Run:

```cmd
docker compose run --rm --build loader
```

The command is successful when the output ends with:

```text
dataset load complete
```

It should also report `OK` for the row-count checks.

The loader can be run again whenever the CSV datasets change. It reloads the data safely.

---

## 6. Build and start the backend

Run:

```cmd
docker compose up -d --build backend
```

Check the backend container:

```cmd
docker compose ps
```

Test the health endpoint:

```cmd
curl http://localhost:8000/health
```

Expected response:

```json
{"status":"ok","service":"timetable-generation-agent"}
```

---

## 7. Open the API documentation

Open this address in a browser:

```text
http://localhost:8000/docs
```

This page lists all available API endpoints and can be used to test the API without writing commands.

---

## 8. Start the frontend

Build and start the frontend container:

```cmd
docker compose up -d --build frontend
```

Open the application at:

```text
http://localhost:5173
```

The frontend shows the API connection status and the active **CP-SAT** solver. It provides dataset upload, automatic timetable generation, timetable views, and Excel export controls. It intentionally starts with an empty timetable and does not display the database's predefined/reference results until a dataset ZIP is uploaded.

---

## 9. Upload a dataset and generate automatically

Create a ZIP file containing the institutional CSV files. The ZIP should contain the files from [datasets/institutional](../datasets/institutional), including `academic_year.csv`, `departments.csv`, `faculty.csv`, `subjects.csv`, `sections.csv`, `rooms.csv`, and `periods.csv`.

You can upload the ZIP from the frontend by selecting **Upload a dataset** and clicking **Upload and generate**. The backend queues the upload, loads the dataset, runs the solver, and the frontend automatically polls the job and displays the generated timetable.

The same workflow can be started from Command Prompt:

```cmd
curl -X POST -F "file=@C:\path\to\institutional-dataset.zip" http://localhost:8000/api/timetable/datasets/upload
```

The response contains a `job_id`. Check processing status by replacing `1` with that ID:

```cmd
curl http://localhost:8000/api/timetable/jobs/1
```

### Stop all running generation jobs

Use these commands if a job is taking too long or multiple uploads were started. The first command stops the backend worker threads; the SQL command marks queued/running jobs as failed; the final command starts the backend again.

Run these commands from `C:\Projects\AI-College-TimeTable-Generation`:

```cmd
docker stop --time 5 timetable-backend
docker compose exec -T db psql -U timetable -d timetable -c "UPDATE generation_jobs SET status='failed', finished_at=now() WHERE status IN ('queued', 'running');"
docker compose up -d backend
```

If the container is already stopped, Docker may report that no running container was found; continue with the database command and `docker compose up -d backend`.

If both `docker stop` and `docker kill` hang, the Docker Desktop engine itself is unresponsive. Press `Ctrl+C`, quit Docker Desktop from the system tray, and start it again. If the tray application does not close, run PowerShell as Administrator:

```powershell
Stop-Process -Name "Docker Desktop" -Force -ErrorAction SilentlyContinue
wsl --shutdown
Start-Process "C:\Program Files\Docker\Docker\Docker Desktop.exe"
```

Wait until Docker Desktop reports that the engine is running, then restart the project:

```cmd
docker compose up -d db
docker compose exec -T db psql -U timetable -d timetable -c "UPDATE generation_jobs SET status='failed', finished_at=now() WHERE status IN ('queued', 'running');"
docker compose up -d --build backend frontend
```

Restarting Docker Desktop does not remove the PostgreSQL volume or project files.

Confirm that no jobs remain active:

```cmd
docker compose exec -T db psql -U timetable -d timetable -c "SELECT job_id, status, started_at, finished_at FROM generation_jobs ORDER BY job_id DESC LIMIT 10;"
```

Wait until the status is `succeeded`. A status of `infeasible` means the uploaded requirements cannot all fit in the configured periods, rooms, or faculty availability; the response includes `violations` and `diagnostics` explaining the result.

The backend uses the CP-SAT constraint solver. CP-SAT combines constraint propagation, SAT conflict learning, presolve, parallel search, and large-neighborhood search for this type of scheduling problem.

See the full explanation in [Algorithm Comparison](./ALGORITHM_COMPARISON.md).

---

## 10. Generate a timetable from the currently loaded dataset

Start a generation job:

```cmd
curl -X POST http://localhost:8000/api/timetable/generate
```

The response contains a `job_id`, for example:

```json
{"job_id":1,"status":"queued","algorithm":"cp-sat"}
```

Check the job status by replacing `1` with the returned job ID:

```cmd
curl http://localhost:8000/api/timetable/jobs/1
```

Wait until the response contains:

```text
"status":"succeeded"
```

If the status is `queued` or `running`, check again after a few seconds.

---

## 11. Download the formatted Excel timetable

After generation succeeds, run:

```cmd
curl -f -o timetable.xlsx http://localhost:8000/api/timetable/export/excel
```

The Excel file will be saved in the current project directory:

```text
C:\Projects\AI-College-TimeTable-Generation\timetable.xlsx
```

To export only section 1:

```cmd
curl -f -o section-1-timetable.xlsx "http://localhost:8000/api/timetable/export/excel?section_id=1"
```

The workbook contains one worksheet per section and includes the timetable grid and subject catalog.

---

## 12. View timetable data directly

Master timetable:

```cmd
curl http://localhost:8000/api/timetable/master
```

Section 1 timetable:

```cmd
curl http://localhost:8000/api/timetable/section/1
```

Faculty 1 timetable:

```cmd
curl http://localhost:8000/api/timetable/faculty/1
```

Room 1 timetable:

```cmd
curl http://localhost:8000/api/timetable/room/1
```

---

## 11. View logs when something fails

Backend logs:

```cmd
docker compose logs --tail=200 backend
```

Database logs:

```cmd
docker compose logs --tail=200 db
```

Follow backend logs continuously:

```cmd
docker compose logs -f backend
```

Press `Ctrl+C` to stop viewing logs. This does not stop the containers.

---

## 12. Stop and start the project later

Stop the containers without deleting database data:

```cmd
docker compose down
```

Start them again later:

```cmd
docker compose up -d db
docker compose up -d backend
```

You do not need to reload the datasets every time unless the database was deleted or the CSV files changed.

---

## 13. Common problems and fixes

### Docker is not running

Error messages may mention that Docker cannot connect to the daemon.

Fix:

1. Open Docker Desktop.
2. Wait until it is fully running.
3. Retry the command.

### Port 5433 is already in use

Change this line in `.env`:

```env
POSTGRES_PORT=5434
```

Then recreate only the containers:

```cmd
docker compose down
docker compose up -d db
docker compose run --rm --build loader
docker compose up -d --build backend
```

### Port 8000 is already in use

Change the backend port mapping in [docker-compose.yml](../docker-compose.yml):

```yaml
- "8001:8000"
```

Then use `http://localhost:8001` instead of `http://localhost:8000`.

### Excel says the file format is invalid

The downloaded file may actually contain an API error response. Rebuild the backend and download again:

```cmd
docker compose up -d --build backend
curl -f -o timetable.xlsx http://localhost:8000/api/timetable/export/excel
```

Always use `curl -f`; it prevents an HTTP error response from being silently saved as an Excel file.

### Database schema does not contain the new columns

Rebuild and run the loader:

```cmd
docker compose run --rm --build loader
```

### Complete database reset

Only use this if you intentionally want to delete all Docker database data:

```cmd
docker compose down -v
docker compose up -d db
docker compose run --rm --build loader
docker compose up -d --build backend
```

The `-v` option permanently deletes the PostgreSQL Docker volume and all data stored in it.

---

## Quick start after the first setup

Once `.env` has been created and the database has already been initialized, the normal startup is:

```cmd
cd /d C:\Projects\AI-College-TimeTable-Generation
docker compose up -d db
docker compose up -d --build backend frontend
curl http://localhost:8000/health
```

The application is then available at:

* Frontend dashboard: <http://localhost:5173>
* Backend API: <http://localhost:8000>
* Backend health check: <http://localhost:8000/health>

For frontend-only development with Vite, keep the backend running with Docker
and use a second terminal:

```cmd
cd /d C:\Projects\AI-College-TimeTable-Generation\frontend
npm install
npm run dev
```

The Vite development server also runs at <http://localhost:5173> and proxies
`/api` and `/health` requests to the backend on port `8000`.

To generate and download a new timetable:

```cmd
curl -X POST http://localhost:8000/api/timetable/generate
curl -f -o timetable.xlsx http://localhost:8000/api/timetable/export/excel
```
