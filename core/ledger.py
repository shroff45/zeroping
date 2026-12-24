# core/ledger.py
# Changes to the ledger: bills, invoices and payments.
# Reading for analysis stays in core/repository.py.
#
# CASH: marking something paid can move the cash balance, because the owner is
# asked. Importing never does, because imported payments are already in the bank.

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import NamedTuple, get_args

import sqlalchemy as sa
from sqlalchemy.orm import Session

from core.money import to_decimal
from core.schemas import Payable

BILL_CATEGORIES = get_args(Payable.model_fields["category"].annotation)


class OpenInvoice(NamedTuple):
    id: int
    client: str
    amount: float
    issue_date: date


class OpenBill(NamedTuple):
    id: int
    payee: str
    amount: float
    due_date: date


class ImportResult(NamedTuple):
    added: int
    settled: int          # open invoices the file shows as paid
    skipped: int          # already in the ledger
    errors: list[str]

    def summary(self) -> str:
        parts = [f"{self.added} added"]
        if self.settled:
            parts.append(f"{self.settled} marked as paid")
        if self.skipped:
            parts.append(f"{self.skipped} already in your ledger, skipped")
        return ", ".join(parts) + "."


# ── Bills ─────────────────────────────────────────────────────────────

def open_bills(session: Session) -> list[OpenBill]:
    rows = session.execute(sa.text(
        "SELECT id, payee, amount, due_date FROM payables "
        "WHERE paid_date IS NULL ORDER BY due_date, id"
    ))
    return [OpenBill(r[0], r[1], float(r[2]), date.fromisoformat(r[3])) for r in rows]


def add_bill(
    session: Session, payee: str, amount: float, due_date: date, category: str, flexible: bool,
) -> None:
    if not payee.strip():
        raise ValueError("Enter who the bill is from.")
    if amount <= 0:
        raise ValueError("The amount must be above zero.")
    if category not in BILL_CATEGORIES:
        raise ValueError("Choose a bill type from the list.")
    session.execute(
        sa.text("INSERT INTO payables (payee, amount, due_date, category, flexible) "
                "VALUES (:p, :a, :d, :c, :f)"),
        {"p": payee.strip(), "a": str(amount), "d": due_date.isoformat(),
         "c": category, "f": int(flexible)},
    )
    session.commit()


def mark_bill_paid(session: Session, bill_id: int, from_cash: bool, paid_date: date | None = None) -> None:
    amount = session.execute(
        sa.text("SELECT amount FROM payables WHERE id = :i AND paid_date IS NULL"), {"i": bill_id}
    ).scalar()
    if amount is None:
        raise ValueError("That bill is no longer open.")
    session.execute(
        sa.text("UPDATE payables SET paid_date = :d WHERE id = :i"),
        {"d": (paid_date or date.today()).isoformat(), "i": bill_id},
    )
    if from_cash:
        _move_cash(session, -to_decimal(amount))
    session.commit()


def delete_bill(session: Session, bill_id: int) -> None:
    session.execute(
        sa.text("DELETE FROM payables WHERE id = :i AND paid_date IS NULL"), {"i": bill_id}
    )
    session.commit()


# ── Invoices ──────────────────────────────────────────────────────────

def client_names(session: Session) -> list[str]:
    return [r[0] for r in session.execute(sa.text("SELECT name FROM clients ORDER BY name"))]


def open_invoices(session: Session) -> list[OpenInvoice]:
    rows = session.execute(sa.text(
        "SELECT r.id, c.name, r.amount, r.issue_date FROM receivables r "
        "JOIN clients c ON c.id = r.client_id "
        "WHERE r.paid_date IS NULL ORDER BY r.issue_date, r.id"
    ))
    return [OpenInvoice(r[0], r[1], float(r[2]), date.fromisoformat(r[3])) for r in rows]


def mark_invoice_paid(session: Session, invoice_id: int, paid_date: date, to_cash: bool) -> None:
    """Close the invoice and add how long it took to the customer's history."""
    amount = _settle(session, invoice_id, paid_date)
    if to_cash:
        _move_cash(session, amount)
    session.commit()


def delete_invoice(session: Session, invoice_id: int) -> None:
    """Remove an invoice added by mistake. Refused while it still has case documents."""
    if session.execute(
        sa.text("SELECT 1 FROM case_documents WHERE receivable_id = :i"), {"i": invoice_id}
    ).scalar():
        raise ValueError("This invoice has documents in its recovery case. Remove them first.")
    for table in ("case_events", "case_facts"):
        session.execute(sa.text(f"DELETE FROM {table} WHERE receivable_id = :i"), {"i": invoice_id})
    session.execute(
        sa.text("DELETE FROM receivables WHERE id = :i AND paid_date IS NULL"), {"i": invoice_id}
    )
    session.commit()


def import_invoices(session: Session, rows: list[dict]) -> ImportResult:
    """
    Add invoices, open or already paid (paid_date set).

    An invoice counts as the same one when customer, amount and issue date all
    match. Identical rows within one file are kept, because each row can match
    only one invoice that was in the ledger before the import.
    """
    added = settled = skipped = 0
    errors: list[str] = []
    used: set[int] = set()

    # Paid rows first, so they claim the paid copies of repeated invoices
    for row in sorted(rows, key=lambda r: r.get("paid_date") is None):
        paid = row.get("paid_date")
        try:
            with session.begin_nested():
                client_id = _client_id(session, row["client"])
                matches = [m for m in session.execute(
                    sa.text("SELECT id, amount, paid_date FROM receivables "
                            "WHERE client_id = :c AND issue_date = :d ORDER BY id"),
                    {"c": client_id, "d": row["issue_date"].isoformat()},
                ) if m[0] not in used and to_decimal(m[1]) == to_decimal(row["amount"])]
                # Prefer the copy in the same state as the row
                matches.sort(key=lambda m: (m[2] is None) != (paid is None))

                if matches:
                    invoice_id, _, already_paid = matches[0]
                    if paid and not already_paid:
                        _settle(session, invoice_id, paid)
                        settled += 1
                    else:
                        skipped += 1
                else:
                    invoice_id = session.execute(
                        sa.text("INSERT INTO receivables (client_id, amount, issue_date, terms_days) "
                                "VALUES (:c, :a, :d, :t)"),
                        {"c": client_id, "a": str(row["amount"]),
                         "d": row["issue_date"].isoformat(), "t": row["terms_days"]},
                    ).lastrowid
                    if paid:
                        _settle(session, invoice_id, paid)
                    added += 1
                used.add(invoice_id)
        except Exception as e:
            errors.append(f"{row.get('client', '?')}: could not be saved ({e})")

    session.commit()
    return ImportResult(added, settled, skipped, errors)


# ── Helpers ───────────────────────────────────────────────────────────

def _client_id(session: Session, name: str) -> int:
    name = name.strip()
    found = session.execute(
        sa.text("SELECT id FROM clients WHERE name = :n COLLATE NOCASE ORDER BY id"), {"n": name}
    ).scalar()
    if found is not None:
        return found
    return session.execute(
        sa.text("INSERT INTO clients (name, contact) VALUES (:n, '')"), {"n": name}
    ).lastrowid


def _settle(session: Session, invoice_id: int, paid_date: date) -> Decimal:
    row = session.execute(
        sa.text("SELECT client_id, amount, issue_date FROM receivables "
                "WHERE id = :i AND paid_date IS NULL"), {"i": invoice_id}
    ).fetchone()
    if row is None:
        raise ValueError("That invoice is no longer open.")
    days = (paid_date - date.fromisoformat(row[2])).days
    if days < 0:
        raise ValueError("The payment date is before the invoice date.")
    session.execute(
        sa.text("UPDATE receivables SET paid_date = :d WHERE id = :i"),
        {"d": paid_date.isoformat(), "i": invoice_id},
    )
    session.execute(
        sa.text("INSERT INTO payment_history (client_id, days_to_pay) VALUES (:c, :n)"),
        {"c": row[0], "n": days},
    )
    return to_decimal(row[1])


def _move_cash(session: Session, change: Decimal) -> None:
    cash = to_decimal(session.execute(sa.text("SELECT cash_balance FROM company WHERE id = 1")).scalar())
    session.execute(
        sa.text("UPDATE company SET cash_balance = :c WHERE id = 1"), {"c": str(cash + change)}
    )
