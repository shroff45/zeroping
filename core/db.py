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


def get_engine() -> sa.Engine:
    global _engine
    if _engine is None:
        _engine = sa.create_engine(
            f"sqlite:///{DB_PATH}",
            connect_args={"check_same_thread": False},
        )
        sa.event.listen(_engine, "connect", _apply_pragmas)
        _upgrade(_engine)
    return _engine


def _upgrade(engine: sa.Engine) -> None:
    """
    Add the per-business columns to a ledger made by an earlier version.
    Those versions applied the demo date and costs to every ledger, so an
    upgraded ledger keeps them until the owner enters their own details.
    """
    with engine.begin() as conn:
        columns = {r[1] for r in conn.execute(sa.text("PRAGMA table_info(company)"))}
        if not columns or "monthly_costs" in columns:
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
