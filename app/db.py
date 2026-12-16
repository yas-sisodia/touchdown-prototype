"""SQLite database: schema, connection helper and small query helpers."""
import os
import sqlite3
import threading
from contextlib import contextmanager

DB_PATH = os.environ.get("TOUCHDOWN_DB", os.path.join(os.path.dirname(__file__), "..", "data", "touchdown.db"))

SCHEMA = """
CREATE TABLE IF NOT EXISTS universities (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    city TEXT NOT NULL,
    winter_start TEXT NOT NULL DEFAULT '10-01',   -- MM-DD
    summer_start TEXT NOT NULL DEFAULT '04-01',
    notes TEXT DEFAULT ''
);

-- A rule is one pre-arrival step. university_id NULL = general rule for everyone.
-- A university rule with the same step_key overrides the general one.
-- days_before_start > 0: before semester start; < 0: after arrival.
CREATE TABLE IF NOT EXISTS rules (
    id INTEGER PRIMARY KEY,
    university_id INTEGER REFERENCES universities(id) ON DELETE CASCADE,
    step_key TEXT NOT NULL,
    title TEXT NOT NULL,
    description TEXT NOT NULL,
    category TEXT NOT NULL,
    days_before_start INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS students (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    email TEXT NOT NULL,
    home_country TEXT NOT NULL,
    university_id INTEGER NOT NULL REFERENCES universities(id),
    term TEXT NOT NULL,              -- e.g. 'WS 2027/28'
    start_date TEXT NOT NULL,        -- ISO date of semester start
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS student_tasks (
    id INTEGER PRIMARY KEY,
    student_id INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE,
    rule_id INTEGER NOT NULL REFERENCES rules(id),
    due_date TEXT NOT NULL,
    done INTEGER NOT NULL DEFAULT 0,
    done_at TEXT
);

CREATE TABLE IF NOT EXISTS faqs (
    id INTEGER PRIMARY KEY,
    university_id INTEGER REFERENCES universities(id) ON DELETE CASCADE,
    question TEXT NOT NULL,
    answer TEXT NOT NULL,
    tags TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT 'seed',   -- seed | counsellor
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS questions (
    id INTEGER PRIMARY KEY,
    student_id INTEGER REFERENCES students(id) ON DELETE SET NULL,
    text TEXT NOT NULL,
    matched_faq_id INTEGER REFERENCES faqs(id) ON DELETE SET NULL,
    score REAL NOT NULL,
    auto_answered INTEGER NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS tickets (
    id INTEGER PRIMARY KEY,
    question_id INTEGER NOT NULL REFERENCES questions(id) ON DELETE CASCADE,
    status TEXT NOT NULL DEFAULT 'open',   -- open | answered
    answer TEXT,
    answered_at TEXT
);

CREATE TABLE IF NOT EXISTS survey_students (
    id INTEGER PRIMARY KEY,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    synthetic INTEGER NOT NULL DEFAULT 0,
    home_country TEXT NOT NULL,
    stage TEXT NOT NULL,             -- researching | offer_received | visa_process | arrived
    confusion INTEGER NOT NULL,      -- 1 (clear) .. 5 (very confusing)
    hours_spent INTEGER NOT NULL,    -- hours spent researching pre-arrival steps
    top_pain TEXT NOT NULL,
    channel TEXT NOT NULL,           -- how they currently get answers
    wtp_eur INTEGER NOT NULL,        -- one-off willingness to pay for guidance
    would_use INTEGER NOT NULL       -- 1..5
);

CREATE TABLE IF NOT EXISTS survey_institutions (
    id INTEGER PRIMARY KEY,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    synthetic INTEGER NOT NULL DEFAULT 0,
    org_type TEXT NOT NULL,          -- consultancy | university
    students_per_year INTEGER NOT NULL,
    repetitive_hours_week REAL NOT NULL,
    share_repetitive_pct INTEGER NOT NULL,
    current_tool TEXT NOT NULL,
    wtp_month_eur INTEGER NOT NULL,
    preferred_model TEXT NOT NULL,   -- per_student | subscription | setup_plus_subscription
    interest INTEGER NOT NULL        -- 1..5
);

-- Accounts. role: student | counsellor | admin. A student account is linked to its timeline (students row).
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    email TEXT NOT NULL UNIQUE,      -- stored lower-case
    password_hash TEXT NOT NULL,     -- pbkdf2_sha256$iterations$salt$hash
    role TEXT NOT NULL CHECK (role IN ('student', 'counsellor', 'admin')),
    student_id INTEGER REFERENCES students(id) ON DELETE SET NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- Only a SHA-256 hash of the cookie token is stored.
CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    expires_at TEXT NOT NULL
);
"""


class Connection(sqlite3.Connection):
    """One connection is shared by all request threads, so write transactions take turns."""
    mirror = None   # set by cloud.FirestoreMirror when the data lives in Firestore

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.write_lock = threading.RLock()


def connect(path: str | None = None) -> sqlite3.Connection:
    path = path or DB_PATH
    if path != ":memory:":
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    conn = sqlite3.connect(path, check_same_thread=False, factory=Connection)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)
    # columns that older databases do not have yet
    for table, column, kind in (("tickets", "answered_by", "INTEGER REFERENCES users(id) ON DELETE SET NULL"),
                                ("tickets", "deleted_at", "TEXT"),          # in the counsellors' bin since then
                                ("questions", "university_id", "INTEGER REFERENCES universities(id) ON DELETE SET NULL")):
        if column not in {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {kind}")
    conn.commit()


@contextmanager
def tx(conn: sqlite3.Connection):
    with conn.write_lock:
        try:
            yield conn
            if conn.mirror:
                conn.mirror.flush(conn)
            conn.commit()
        except Exception as e:
            conn.rollback()
            if conn.mirror:
                conn.mirror.recover(conn, e)
            raise


def rows(conn, sql, params=()):
    return [dict(r) for r in conn.execute(sql, params).fetchall()]


def one(conn, sql, params=()):
    r = conn.execute(sql, params).fetchone()
    return dict(r) if r else None


def scalar(conn, sql, params=()):
    r = conn.execute(sql, params).fetchone()
    return r[0] if r else None
