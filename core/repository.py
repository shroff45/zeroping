# core/repository.py
# B25 — Single DB read → frozen CompanySnapshot
# Owner: Pranav
# Deps: B05, B06, B07
#
# RULE: One function. One read. Returns frozen snapshot.
# Everything downstream is a pure function of this object.
# No second DB read anywhere in the codebase.

from __future__ import annotations

from datetime import date

import sqlalchemy as sa
from sqlalchemy.orm import Session

from core.config import MIN_CASH_BUFFER
from core.schemas import (
    CompanySnapshot,
    MonthlyNet,
    PaymentRecord,
    Payable,
    Receivable,
    RecurringOutflow,
)


def company_as_of(session: Session, today: date | None = None) -> date:
    """The fixed date of the sample business, or today."""
    fixed = session.execute(sa.text("SELECT as_of_date FROM company WHERE id = 1")).scalar()
    return date.fromisoformat(fixed) if fixed else (today or date.today())


def load_snapshot(session: Session, today: date | None = None) -> CompanySnapshot:
    """
    Read the database exactly once.
    Return a frozen CompanySnapshot.

    The demo ledger stores a fixed date so its story never changes.
    Every other ledger is judged as of today.

    Option B is enforced here:
      receivables query filters WHERE paid_date IS NULL
      The snapshot contains open invoices only.
      Engines never see paid invoices.
      Engines never reference paid_date.
    """

    # ── Company ──────────────────────────────────────────────────
    cash_row = session.execute(
        sa.text("SELECT cash_balance, name, min_buffer, monthly_costs, udyam_number FROM company WHERE id = 1")
    ).fetchone()

    if cash_row is None:
        raise RuntimeError(
            "Company row missing. Run data/seed.py first."
        )
    cash_balance = float(cash_row[0])
    as_of = company_as_of(session, today)

    cost_rows = session.execute(sa.text(
        "SELECT name, amount, day_of_month FROM recurring_outflows ORDER BY id"
    )).fetchall()

    # ── Open receivables (Option B: paid_date IS NULL) ────────────
    recv_rows = session.execute(sa.text("""
        SELECT c.name, r.amount, r.issue_date, r.terms_days
        FROM   receivables r
        JOIN   clients c ON c.id = r.client_id
        WHERE  r.paid_date IS NULL
    """)).fetchall()

    receivables = tuple(
        Receivable(
            client=row[0],
            amount=float(row[1]),
            issue_date=date.fromisoformat(row[2]),
            terms_days=int(row[3]),
        )
        for row in recv_rows
    )

    # ── Payables ──────────────────────────────────────────────────
    pay_rows = session.execute(sa.text("""
        SELECT payee, amount, due_date, category, flexible
        FROM   payables
        WHERE  paid_date IS NULL
        ORDER  BY due_date ASC
    """)).fetchall()

    payables = tuple(
        Payable(
            payee=row[0],
            amount=float(row[1]),
            due_date=date.fromisoformat(row[2]),
            category=row[3],
            flexible=bool(row[4]),
        )
        for row in pay_rows
    )

    # ── Payment history ───────────────────────────────────────────
    hist_rows = session.execute(sa.text("""
        SELECT c.name, h.days_to_pay
        FROM   payment_history h
        JOIN   clients c ON c.id = h.client_id
        ORDER  BY h.id ASC
    """)).fetchall()

    payment_history = tuple(
        PaymentRecord(
            client=row[0],
            days_to_pay=int(row[1]),
        )
        for row in hist_rows
    )

    # ── Monthly history ───────────────────────────────────────────
    monthly_rows = session.execute(sa.text("""
        SELECT month, net_flow, money_in
        FROM   monthly_history
        ORDER  BY month ASC
    """)).fetchall()

    monthly_history = tuple(
        MonthlyNet(
            month=row[0],
            net_flow=float(row[1]),
            money_in=None if row[2] is None else float(row[2]),
        )
        for row in monthly_rows
    )

    return CompanySnapshot(
        as_of=as_of,
        company_name=cash_row[1],
        cash_balance=cash_balance,
        monthly_costs=float(cash_row[3]),
        min_buffer=MIN_CASH_BUFFER if cash_row[2] is None else float(cash_row[2]),
        udyam_number=cash_row[4],
        recurring_outflows=tuple(
            RecurringOutflow(name=r[0], amount=float(r[1]), day_of_month=int(r[2]))
            for r in cost_rows
        ),
        receivables=receivables,
        payables=payables,
        payment_history=payment_history,
        monthly_history=monthly_history,
    )


# ── Ledger set-up ────────────────────────────────────────────────────

Cost = tuple[str, float, int]   # name, monthly amount, day of month


def is_demo(session: Session) -> bool:
    """True while the ledger is the sample business with its fixed date."""
    return session.execute(
        sa.text("SELECT as_of_date FROM company WHERE id = 1")
    ).scalar() is not None


def start_own_ledger(session: Session, name: str, cash: float, costs: list[Cost]) -> None:
    """Remove the sample data and start a real ledger, judged as of today."""
    if not is_demo(session):
        raise ValueError("This ledger already holds your own data.")
    if not name.strip():
        raise ValueError("Enter your business name.")
    rows = _checked_costs(costs)

    for table in ("case_events", "case_documents", "case_facts", "receivables", "payables", "payment_history", "monthly_history", "clients"):
        session.execute(sa.text(f"DELETE FROM {table}"))
    session.execute(
        sa.text("UPDATE company SET name = :n, cash_balance = :c, as_of_date = NULL, "
                "udyam_number = NULL, udyam_date = NULL, size = NULL, activity = NULL, min_buffer = NULL "
                "WHERE id = 1"),
        {"n": name.strip(), "c": str(cash)},
    )
    _write_costs(session, rows)
    session.commit()


def update_costs(session: Session, costs: list[Cost]) -> None:
    """Replace the regular monthly costs. Nothing else in the ledger changes."""
    _write_costs(session, _checked_costs(costs))
    session.commit()


def update_buffer(session: Session, amount: float) -> None:
    """The cash the owner never wants to go below."""
    if amount < 0:
        raise ValueError("The safety buffer cannot be negative.")
    session.execute(sa.text("UPDATE company SET min_buffer = :b WHERE id = 1"), {"b": str(amount)})
    session.commit()


def _checked_costs(costs: list[Cost]) -> list[RecurringOutflow]:
    if not costs:
        raise ValueError("Add at least one regular monthly cost.")
    if any(not name.strip() for name, _, _ in costs):
        raise ValueError("Give every cost a name.")
    # RecurringOutflow rejects amounts of zero or less and days outside 1-31
    return [RecurringOutflow(name=n.strip(), amount=a, day_of_month=d) for n, a, d in costs]


def _write_costs(session: Session, rows: list[RecurringOutflow]) -> None:
    session.execute(sa.text("DELETE FROM recurring_outflows"))
    for r in rows:
        session.execute(
            sa.text("INSERT INTO recurring_outflows (name, amount, day_of_month) VALUES (:n, :a, :d)"),
            {"n": r.name, "a": str(r.amount), "d": r.day_of_month},
        )
    session.execute(
        sa.text("UPDATE company SET monthly_costs = :m WHERE id = 1"),
        {"m": str(sum(r.amount for r in rows))},
    )
