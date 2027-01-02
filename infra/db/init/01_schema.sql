-- Schema for the AI-Powered College-Wide Faculty Timetable Generation Agent.
-- Executed automatically by postgres on first boot of an empty data volume
-- (mounted at /docker-entrypoint-initdb.d by docker-compose.yml).
--
-- Design rules from the requirements document (section 9):
--   * subject_requirements holds what SHOULD be scheduled
--   * timetable_entries   holds what WAS scheduled
--   * every table keeps a record_source column so generated sample rows,
--     benchmark rows and (later) real institutional rows stay distinguishable
--   * foreign keys and indexes enforce integrity and keep view queries fast

-- ------------------------------------------------------------- masters

CREATE TABLE departments (
    department_id   INTEGER PRIMARY KEY,
    department_name TEXT    NOT NULL,
    department_code TEXT    NOT NULL UNIQUE,
    record_source   TEXT    NOT NULL
);

CREATE TABLE faculty (
    faculty_id    INTEGER PRIMARY KEY,
    name          TEXT    NOT NULL,
    department_id INTEGER NOT NULL REFERENCES departments (department_id),
    record_source TEXT    NOT NULL
);

CREATE TABLE subjects (
    subject_id    INTEGER PRIMARY KEY,
    subject_name  TEXT    NOT NULL,
    subject_code  TEXT    NOT NULL UNIQUE,
    subject_acronym     TEXT NOT NULL DEFAULT '',
    subject_sub_acronym TEXT NOT NULL DEFAULT '',
    department_id INTEGER NOT NULL REFERENCES departments (department_id),
    year          INTEGER NOT NULL CHECK (year BETWEEN 1 AND 4),
    has_lab       INTEGER NOT NULL DEFAULT 0 CHECK (has_lab IN (0, 1)),
    record_source TEXT    NOT NULL
);

CREATE TABLE sections (
    section_id    INTEGER PRIMARY KEY,
    department_id INTEGER NOT NULL REFERENCES departments (department_id),
    year          INTEGER NOT NULL CHECK (year BETWEEN 1 AND 4),
    semester      TEXT    NOT NULL,
    strength      INTEGER NOT NULL CHECK (strength > 0),
    section_label TEXT    NOT NULL,
    record_source TEXT    NOT NULL
);

CREATE TABLE rooms (
    room_id       INTEGER PRIMARY KEY,
    room_name     TEXT    NOT NULL UNIQUE,
    room_type     TEXT    NOT NULL CHECK (room_type IN ('classroom', 'lab')),
    capacity      INTEGER NOT NULL CHECK (capacity > 0),
    equipment     TEXT    NOT NULL DEFAULT '',
    department_id INTEGER REFERENCES departments (department_id),
    building      TEXT    NOT NULL DEFAULT '',
    record_source TEXT    NOT NULL
);

CREATE TABLE periods (
    period_id     INTEGER PRIMARY KEY,
    day           TEXT    NOT NULL CHECK (day IN ('Mon', 'Tue', 'Wed', 'Thu', 'Fri')),
    period_number INTEGER NOT NULL CHECK (period_number BETWEEN 1 AND 10),
    start_time    TIME    NOT NULL,
    end_time      TIME    NOT NULL,
    record_source TEXT    NOT NULL,
    UNIQUE (day, period_number)
);

CREATE TABLE academic_years (
    academic_year TEXT PRIMARY KEY,
    semester      TEXT    NOT NULL,
    working_days  TEXT    NOT NULL,   -- comma-separated day names
    holidays      TEXT    NOT NULL DEFAULT '',  -- semicolon-separated dates
    record_source TEXT    NOT NULL,
    UNIQUE (academic_year, semester)
);

-- --------------------------------------------------- availability / limits

CREATE TABLE faculty_availability (
    faculty_id          INTEGER NOT NULL REFERENCES faculty (faculty_id),
    day                 TEXT    NOT NULL CHECK (day IN ('Mon', 'Tue', 'Wed', 'Thu', 'Fri')),
    unavailable_periods TEXT    NOT NULL,   -- comma-separated period numbers
    record_source       TEXT    NOT NULL,
    PRIMARY KEY (faculty_id, day)
);

CREATE TABLE faculty_workload (
    faculty_id       INTEGER PRIMARY KEY REFERENCES faculty (faculty_id),
    max_daily_hours  INTEGER NOT NULL CHECK (max_daily_hours > 0),
    max_weekly_hours INTEGER NOT NULL CHECK (max_weekly_hours > 0),
    record_source     TEXT    NOT NULL
);

CREATE TABLE room_availability (
    room_id            INTEGER NOT NULL REFERENCES rooms (room_id),
    day                TEXT    NOT NULL CHECK (day IN ('Mon', 'Tue', 'Wed', 'Thu', 'Fri')),
    unavailable_periods TEXT   NOT NULL,
    record_source      TEXT    NOT NULL,
    PRIMARY KEY (room_id, day)
);

-- ------------------------------------------------ mappings / requirements

CREATE TABLE faculty_subjects (
    faculty_id    INTEGER NOT NULL REFERENCES faculty (faculty_id),
    subject_id    INTEGER NOT NULL REFERENCES subjects (subject_id),
    record_source TEXT    NOT NULL,
    PRIMARY KEY (faculty_id, subject_id)
);

CREATE TABLE subject_requirements (
    subject_id                 INTEGER NOT NULL REFERENCES subjects (subject_id),
    section_id                 INTEGER NOT NULL REFERENCES sections (section_id),
    theory_hours               INTEGER NOT NULL CHECK (theory_hours >= 0),
    practical_hours            INTEGER NOT NULL CHECK (practical_hours >= 0),
    theory_session_duration    INTEGER NOT NULL CHECK (theory_session_duration > 0),
    practical_session_duration INTEGER NOT NULL CHECK (practical_session_duration >= 0),
    session_duration           INTEGER NOT NULL CHECK (session_duration > 0),
    record_source              TEXT    NOT NULL,
    PRIMARY KEY (subject_id, section_id)
);

CREATE TABLE section_subjects (
    section_id    INTEGER NOT NULL REFERENCES sections (section_id),
    subject_id    INTEGER NOT NULL REFERENCES subjects (subject_id),
    faculty_id    INTEGER NOT NULL REFERENCES faculty (faculty_id),
    weekly_hours  INTEGER NOT NULL CHECK (weekly_hours > 0),
    record_source TEXT    NOT NULL,
    PRIMARY KEY (section_id, subject_id)
);

CREATE TABLE lab_requirements (
    subject_id           INTEGER PRIMARY KEY REFERENCES subjects (subject_id),
    consecutive_periods  INTEGER NOT NULL CHECK (consecutive_periods > 0),
    room_type            TEXT    NOT NULL,
    required_equipment   TEXT    NOT NULL,
    record_source        TEXT    NOT NULL
);

-- -------------------------------------------- AI-agent approved constraints

CREATE TABLE constraints (
    constraint_id SERIAL PRIMARY KEY,
    kind          TEXT    NOT NULL,          -- hard / soft
    scope         TEXT    NOT NULL,          -- faculty / room / section / subject / time
    params        JSONB   NOT NULL,
    source_text   TEXT,                      -- original natural-language instruction
    status        TEXT    NOT NULL DEFAULT 'approved' CHECK (status IN ('draft', 'approved', 'rejected')),
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    record_source TEXT    NOT NULL
);

-- ------------------------------------------------ timetable output storage

CREATE TABLE timetable_versions (
    version_id     SERIAL PRIMARY KEY,
    label         TEXT    NOT NULL UNIQUE,
    status        TEXT    NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'reference', 'approved', 'rejected')),
    objective_score DOUBLE PRECISION,
    solver_run_id  TEXT,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE timetable_entries (
    entry_id     SERIAL PRIMARY KEY,
    version_id   INTEGER NOT NULL REFERENCES timetable_versions (version_id),
    section_id   INTEGER NOT NULL REFERENCES sections (section_id),
    subject_id   INTEGER NOT NULL REFERENCES subjects (subject_id),
    faculty_id   INTEGER NOT NULL REFERENCES faculty (faculty_id),
    room_id       INTEGER NOT NULL REFERENCES rooms (room_id),
    day          TEXT    NOT NULL CHECK (day IN ('Mon', 'Tue', 'Wed', 'Thu', 'Fri')),
    start_period INTEGER NOT NULL CHECK (start_period BETWEEN 1 AND 10),
    end_period   INTEGER NOT NULL CHECK (end_period BETWEEN 1 AND 10),
    duration     INTEGER NOT NULL CHECK (duration > 0),
    session_type TEXT    NOT NULL CHECK (session_type IN ('theory', 'lab')),
    record_source TEXT    NOT NULL,
    CHECK (end_period >= start_period)
);

CREATE INDEX idx_timetable_entries_version ON timetable_entries (version_id);
CREATE INDEX idx_timetable_entries_faculty ON timetable_entries (faculty_id, day);
CREATE INDEX idx_timetable_entries_room    ON timetable_entries (room_id, day);
CREATE INDEX idx_timetable_entries_section ON timetable_entries (section_id, day);
CREATE INDEX idx_timetable_entries_day     ON timetable_entries (day, start_period);

-- ------------------------------------------------ solver job bookkeeping

CREATE TABLE generation_jobs (
    job_id      SERIAL PRIMARY KEY,
    status      TEXT    NOT NULL DEFAULT 'queued' CHECK (status IN ('queued', 'running', 'succeeded', 'failed', 'infeasible')),
    params      JSONB   NOT NULL,
    started_at  TIMESTAMPTZ,
    finished_at TIMESTAMPTZ,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE generation_reports (
    report_id        SERIAL PRIMARY KEY,
    job_id           INTEGER NOT NULL REFERENCES generation_jobs (job_id),
    objective_score  DOUBLE PRECISION,
    violations       JSONB,
    diagnostics      JSONB,
    runtime_seconds  DOUBLE PRECISION,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);
