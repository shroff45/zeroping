# core/db.py

import sqlite3
import shutil
from pathlib import Path
from contextlib import contextmanager
import sqlalchemy as sa
from sqlalchemy.orm import Session

DB_PATH     = Path("data/ledgeai.db")
GOLDEN_PATH = Path("data/golden.db")

_engine: sa.Engine | None = None


def _apply_pragmas(conn, _):
    cursor = conn.cursor()
    cursor.execute("PRAGMA journal_mode=WAL")
    cursor.execute("PRAGMA busy_timeout=5000")
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.close()


def _start_with_sample() -> None:
    """First launch: open the sample business. A ledger holding any table is never replaced."""
    if DB_PATH.exists():
        conn = sqlite3.connect(DB_PATH)
        try:
            if conn.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone():
                return
        finally:
            conn.close()
    if GOLDEN_PATH.exists():
        shutil.copy(GOLDEN_PATH, DB_PATH)


def get_engine() -> sa.Engine:
    global _engine
    if _engine is None:
        _start_with_sample()
        _engine = sa.create_engine(
            f"sqlite:///{DB_PATH}",
            connect_args={"check_same_thread": False},
        )
        sa.event.listen(_engine, "connect", _apply_pragmas)
        _upgrade(_engine)
    return _engine


# Recovery cases (core/case_store.py). Also used by data/seed.py.
CASE_TABLES = """
CREATE TABLE IF NOT EXISTS case_facts (
    receivable_id INTEGER PRIMARY KEY REFERENCES receivables(id),
    facts TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS case_documents (
    id INTEGER PRIMARY KEY, receivable_id INTEGER NOT NULL REFERENCES receivables(id),
    filename TEXT NOT NULL, sha256 TEXT NOT NULL, data BLOB NOT NULL, parsed TEXT NOT NULL,
    UNIQUE (receivable_id, sha256)
);
CREATE TABLE IF NOT EXISTS case_events (
    id INTEGER PRIMARY KEY, receivable_id INTEGER NOT NULL REFERENCES receivables(id),
    at TEXT NOT NULL, kind TEXT NOT NULL, detail TEXT NOT NULL
);
"""


def _upgrade(engine: sa.Engine) -> None:
    """
    Bring a ledger made by an earlier version up to date.

    The first versions applied the demo date and costs to every ledger, so an
    upgraded ledger keeps them until the owner enters their own details.
    """
    with engine.begin() as conn:
        def columns_of(table):
            return {r[1] for r in conn.execute(sa.text(f"PRAGMA table_info({table})"))}

        if "paid_date" not in (columns_of("payables") or {"paid_date"}):
            conn.execute(sa.text("ALTER TABLE payables ADD COLUMN paid_date TEXT"))

        if "money_in" not in (columns_of("monthly_history") or {"money_in"}):
            conn.execute(sa.text("ALTER TABLE monthly_history ADD COLUMN money_in TEXT"))

        columns = columns_of("company")
        if not columns:
            return
        for name in ("udyam_number", "udyam_date", "size", "activity", "min_buffer"):
            if name not in columns:
                conn.execute(sa.text(f"ALTER TABLE company ADD COLUMN {name} TEXT"))
        for statement in CASE_TABLES.split(";"):
            if statement.strip():
                conn.execute(sa.text(statement))

        if "monthly_costs" in columns:
            return
        for name in ("name", "as_of_date", "monthly_costs"):
            conn.execute(sa.text(f"ALTER TABLE company ADD COLUMN {name} TEXT"))
        conn.execute(sa.text(
            "UPDATE company SET name = 'Priya Designs', "
            "as_of_date = '2026-07-18', monthly_costs = '169500.0'"
        ))
        conn.execute(sa.text("""
            CREATE TABLE recurring_outflows (
                id INTEGER PRIMARY KEY, name TEXT NOT NULL, amount TEXT NOT NULL,
                day_of_month INTEGER NOT NULL CHECK(day_of_month BETWEEN 1 AND 31)
            )"""))
        conn.execute(sa.text(
            "INSERT INTO recurring_outflows VALUES (1, 'Broadband', '4500.0', 25)"
        ))


@contextmanager
def get_session():
    with Session(get_engine()) as session:
        yield session


def reset_to_golden():
    """200ms. Works mid-demo. The entire WAL contingency in one line."""
    global _engine
    if _engine:
        _engine.dispose()
        _engine = None
    shutil.copy(GOLDEN_PATH, DB_PATH)
