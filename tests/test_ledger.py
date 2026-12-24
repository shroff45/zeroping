"""Keeping a ledger up to date: bills, payments, repeat imports and approved reminders."""

from datetime import date, timedelta

import pytest
import sqlalchemy as sa

import core.db as db
from core.ledger import (
    add_bill, delete_bill, delete_invoice, import_invoices, mark_bill_paid,
    mark_invoice_paid, open_bills, open_invoices,
)
from core.pipeline import run_pipeline
from core.repository import load_snapshot, start_own_ledger
from data.csv_import import parse_csv

TODAY = date(2026, 12, 24)


@pytest.fixture
def s(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "ledgeai.db")
    monkeypatch.setattr(db, "_engine", None)
    db.reset_to_golden()
    with db.get_session() as session:
        start_own_ledger(session, "Asha Traders", 200_000, [("Rent", 20_000, 1)])
        yield session
    db._engine.dispose()


def snap(s):
    return load_snapshot(s, today=TODAY)


def inv(client="Ravi", amount=1000.0, issued=date(2026, 11, 1), paid=None):
    return {"client": client, "amount": amount, "issue_date": issued,
            "terms_days": 30, "paid_date": paid}


# ── Bills ─────────────────────────────────────────────────────────────

def test_bill_enters_the_plan_and_leaves_it_when_paid(s):
    add_bill(s, "Sharma Timber", 30_000, date(2026, 12, 28), "vendor", flexible=False)
    assert [d.payee for d in run_pipeline(snap(s)).payments.decisions] == ["Sharma Timber"]
    mark_bill_paid(s, open_bills(s)[0].id, from_cash=True)
    assert snap(s).payables == ()
    assert snap(s).cash_balance == 170_000


def test_paying_a_bill_already_in_the_bank_balance_leaves_cash_alone(s):
    add_bill(s, "X", 30_000, TODAY, "vendor", flexible=True)
    mark_bill_paid(s, open_bills(s)[0].id, from_cash=False)
    assert snap(s).cash_balance == 200_000


def test_bill_cannot_be_paid_twice(s):
    add_bill(s, "X", 30_000, TODAY, "vendor", flexible=True)
    bill = open_bills(s)[0].id
    mark_bill_paid(s, bill, from_cash=True)
    with pytest.raises(ValueError):
        mark_bill_paid(s, bill, from_cash=True)
    assert snap(s).cash_balance == 170_000


@pytest.mark.parametrize("payee,amount,category", [("", 1, "rent"), ("X", 0, "rent"), ("X", 1, "zzz")])
def test_bad_bill_is_refused(s, payee, amount, category):
    with pytest.raises(ValueError):
        add_bill(s, payee, amount, TODAY, category, flexible=False)
    assert open_bills(s) == []


def test_mistaken_bill_and_invoice_can_be_deleted(s):
    add_bill(s, "Typo", 5, TODAY, "vendor", flexible=True)
    import_invoices(s, [inv()])
    delete_bill(s, open_bills(s)[0].id)
    delete_invoice(s, open_invoices(s)[0].id)
    assert snap(s).payables == snap(s).receivables == ()
    assert snap(s).cash_balance == 200_000


# ── Payments received ─────────────────────────────────────────────────

def test_marking_an_invoice_paid_updates_cash_and_history(s):
    import_invoices(s, [inv()])
    mark_invoice_paid(s, open_invoices(s)[0].id, date(2026, 12, 11), to_cash=True)
    after = snap(s)
    assert after.receivables == ()
    assert after.cash_balance == 201_000
    assert [(p.client, p.days_to_pay) for p in after.payment_history] == [("Ravi", 40)]


def test_payment_before_the_invoice_is_refused(s):
    import_invoices(s, [inv()])
    with pytest.raises(ValueError):
        mark_invoice_paid(s, open_invoices(s)[0].id, date(2026, 10, 31), to_cash=True)
    assert len(snap(s).receivables) == 1


def test_past_payments_let_a_new_customer_be_judged(s):
    past = [inv(issued=date(2026, m, 1), paid=date(2026, m, 1) + timedelta(days=d))
            for m, d in ((3, 28), (4, 30), (5, 32), (6, 30))]
    import_invoices(s, past + [inv(issued=TODAY - timedelta(days=60))])
    [a] = run_pipeline(snap(s)).anomalies.anomalies
    assert a.severity == "ANOMALY"
    assert snap(s).cash_balance == 200_000   # imports never move cash


# ── Repeat imports ────────────────────────────────────────────────────

def test_importing_the_same_file_twice_adds_nothing(s):
    rows = [inv(), inv(), inv("Meena"), inv(issued=date(2026, 5, 1), paid=date(2026, 6, 1))]
    first = import_invoices(s, rows)
    again = import_invoices(s, [dict(r, client=r["client"].upper() + " ") for r in rows])
    assert (first.added, first.skipped) == (4, 0)   # two identical rows in one file are kept
    assert (again.added, again.settled, again.skipped) == (0, 0, 4)
    assert len(snap(s).receivables) == 3
    assert len(snap(s).payment_history) == 1


def test_newer_file_showing_a_payment_settles_the_open_invoice(s):
    import_invoices(s, [inv()])
    r = import_invoices(s, [inv(paid=date(2026, 12, 1))])
    assert (r.added, r.settled) == (0, 1)
    assert snap(s).receivables == ()
    assert snap(s).payment_history[0].days_to_pay == 30


def test_paid_invoice_is_not_reopened_by_an_old_file(s):
    import_invoices(s, [inv()])
    mark_invoice_paid(s, open_invoices(s)[0].id, date(2026, 12, 1), to_cash=False)
    assert import_invoices(s, [inv()]).skipped == 1
    assert snap(s).receivables == ()


def test_csv_reads_an_optional_paid_date():
    rows, errors = parse_csv_text(
        "client,amount,date,paid_date\n"
        "Ravi,1000,01/11/2026,\n"
        "Ravi,1000,01/05/2026,31/05/2026\n"
        "Ravi,1000,01/05/2026,01/04/2026\n"
        "Ravi,1000,01/05/2026,soon\n")
    assert [r["paid_date"] for r in rows] == [None, date(2026, 5, 31)]
    assert len(errors) == 2


def parse_csv_text(text):
    from io import BytesIO
    return parse_csv(BytesIO(text.encode()))


# ── Existing ledgers ──────────────────────────────────────────────────

def test_ledger_without_paid_bills_column_is_upgraded(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "l.db")
    monkeypatch.setattr(db, "_engine", None)
    db.reset_to_golden()
    import sqlite3
    con = sqlite3.connect(db.DB_PATH)
    if "paid_date" in {r[1] for r in con.execute("PRAGMA table_info(payables)")}:
        con.execute("ALTER TABLE payables DROP COLUMN paid_date")
    con.commit(); con.close()
    with db.get_session() as session:
        assert len(open_bills(session)) == 4
        assert session.execute(sa.text("SELECT COUNT(paid_date) FROM payables")).scalar() == 0
    db._engine.dispose()


# ── Screens ───────────────────────────────────────────────────────────

@pytest.fixture
def app(tmp_path, monkeypatch):
    from pathlib import Path
    from streamlit.testing.v1 import AppTest
    import llm.cache as cache
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "ledgeai.db")
    monkeypatch.setattr(db, "_engine", None)
    monkeypatch.setattr(cache, "CACHE_DB", tmp_path / "cache.db")
    monkeypatch.setattr("llm.backend.OllamaBackend.health", lambda self: False)
    db.reset_to_golden()
    at = AppTest.from_file(str(Path(__file__).parent.parent / "app.py"), default_timeout=30).run()
    at.button(key="btn_analyse").click().run()
    yield at
    db._engine.dispose()


def links(at):
    from urllib.parse import unquote
    return " ".join(unquote(m.value) for m in at.markdown if "href" in m.value)


def test_only_the_approved_wording_can_be_sent(app):
    app.button(key="btn_email_Apex Builders").click().run()
    assert links(app) == ""                       # nothing to send before approval
    [wa] = [t for t in app.text_area if t.label == "WhatsApp message"]
    [body] = [t for t in app.text_area if t.label == "Email body"]
    wa.set_value("Edited WhatsApp"); body.set_value("Edited email")
    app.button(key="approve_Apex Builders").click().run()
    assert not app.exception
    assert "Edited WhatsApp" in links(app) and "Edited email" in links(app)
    assert "Priya Designs" not in links(app)


def test_two_late_invoices_from_one_customer_do_not_break_the_screen(app):
    with db.get_session() as session:
        import_invoices(session, [inv("Apex Builders", 9000.0, date(2026, 4, 1))])
    app.button(key="btn_analyse").click().run()
    assert not app.exception


def test_marking_paid_on_screen_refreshes_the_result(app):
    app.button(key="invoice_update_save").click().run()
    assert not app.exception
    with db.get_session() as session:
        assert len(open_invoices(session)) == 1
    assert len(app.session_state.result.snapshot.receivables) == 1


def test_bill_added_on_screen_appears_in_the_plan(app):
    [payee] = [t for t in app.text_input if t.label == "Who is it from?"]
    payee.set_value("Power Co")
    [n for n in app.number_input if n.label == "Amount (₹)"][-1].set_value(9000.0)
    [b] = [b for b in app.button if b.label == "Add bill"]
    b.click().run()
    assert not app.exception
    assert any("Power Co" in m.value for m in app.success)
    assert any(m.value == "**Power Co**" for m in app.markdown)
