"""Behaviour with a real business's data: real dates, own costs, fair late-payer checks."""

import sqlite3
from datetime import date, timedelta

import pytest
import sqlalchemy as sa
from sqlalchemy.orm import Session

import core.db as db
from core.pipeline import run_pipeline
from core.schemas import Payable, PaymentRecord, Receivable, make_fixture_snapshot

TODAY = date(2027, 2, 10)


def _snap(**changes):
    from core.schemas import CompanySnapshot
    data = make_fixture_snapshot().model_dump()
    data.update(changes)
    return CompanySnapshot(**data)


def _single_invoice(days_old, history, as_of=TODAY):
    snap = _snap(
        as_of=as_of,
        receivables=(Receivable(client="C", amount=1000.0,
                                issue_date=as_of - timedelta(days=days_old)),),
        payment_history=tuple(PaymentRecord(client="C", days_to_pay=d) for d in history),
    )
    return run_pipeline(snap)


# ── Dates ─────────────────────────────────────────────────────────────

def test_every_engine_uses_the_snapshot_date():
    """Moving all dates by the same amount must not change any date-relative result."""
    base = make_fixture_snapshot()
    shift = TODAY - base.as_of
    moved = _snap(
        as_of=TODAY,
        recurring_outflows=(),
        receivables=tuple(r.model_copy(update={"issue_date": r.issue_date + shift})
                          for r in base.receivables),
        payables=tuple(p.model_copy(update={"due_date": p.due_date + shift})
                       for p in base.payables),
    )
    a = run_pipeline(_snap(recurring_outflows=()))
    b = run_pipeline(moved)
    assert b.anomalies == a.anomalies
    assert b.liquidity == a.liquidity
    assert b.projection == a.projection
    assert [(d.payee, d.action, d.reason) for d in b.payments.decisions] == \
           [(d.payee, d.action, d.reason) for d in a.payments.decisions]


def test_gst_events_are_relative_to_the_snapshot_date():
    events = run_pipeline(_snap(as_of=TODAY)).gst_calendar.events
    assert events
    for e in events:
        assert e.days_until_due == (e.due_date - TODAY).days


def test_overdue_bill_still_counts_in_the_forecast():
    bill = Payable(payee="Old", amount=10_000.0, due_date=TODAY - timedelta(days=5),
                   category="vendor", flexible=False)
    snap = _snap(as_of=TODAY, receivables=(), payables=(bill,), recurring_outflows=())
    assert run_pipeline(snap).projection.daily_expected[0] == snap.cash_balance - 10_000


# ── Costs ─────────────────────────────────────────────────────────────

def test_runway_uses_the_companys_own_costs():
    low = run_pipeline(_snap(monthly_costs=60_000.0)).liquidity
    high = run_pipeline(_snap(monthly_costs=120_000.0)).liquidity
    assert low.runway_days == pytest.approx((117_000 - 50_000) / 2_000, abs=0.1)
    assert high.runway_days == pytest.approx(low.runway_days / 2, abs=0.1)


def test_recurring_costs_cover_the_whole_90_days():
    """From 10 Feb, a cost on the 5th falls in Mar, Apr and May."""
    snap = _snap(as_of=TODAY, receivables=(), payables=(),
                 recurring_outflows=({"name": "Rent", "amount": 1000.0, "day_of_month": 5},))
    assert run_pipeline(snap).projection.day90 == snap.cash_balance - 3000


def test_new_business_without_history_gets_sensible_ratios():
    snap = _snap(as_of=TODAY, monthly_history=(), payables=(), payment_history=(),
                 receivables=(Receivable(client="C", amount=5000.0,
                                         issue_date=TODAY - timedelta(days=20)),))
    liq = run_pipeline(snap).liquidity
    assert not liq.is_fallback
    assert liq.dso_days == 20
    assert liq.quick_ratio > 0


# ── Late payers ───────────────────────────────────────────────────────

METRO = [26, 28, 29, 31, 33, 35]


def test_delay_the_customer_has_shown_before_is_not_abnormal():
    for days in range(20, 36):
        assert _single_invoice(days, METRO).anomalies.anomalies[0].severity != "ANOMALY", days


def test_clearly_late_invoice_is_still_flagged_and_excluded():
    r = _single_invoice(50, METRO)
    assert r.anomalies.anomalies[0].severity == "ANOMALY"
    assert r.projection.excluded_receivables == ("C",)


def test_customer_who_always_pays_on_the_same_day():
    """Identical history used to crash the check and mark every customer NORMAL."""
    r = _single_invoice(60, [30, 30, 30, 30])
    assert not r.anomalies.is_fallback
    assert r.anomalies.anomalies[0].severity == "ANOMALY"
    assert _single_invoice(31, [30, 30, 30, 30]).anomalies.anomalies[0].severity == "NORMAL"


# ── What-if ───────────────────────────────────────────────────────────

def test_what_if_counts_every_open_invoice_of_the_customer():
    from engine.what_if import what_if_scenario
    base = make_fixture_snapshot()
    extra = Receivable(client="Apex Builders", amount=15_000.0, issue_date=date(2026, 7, 1))
    snap = _snap(receivables=base.receivables + (extra,))
    w = what_if_scenario(snap, "Apex Builders")
    assert w.delta_cash == 200_000
    assert w.new_runway_days > run_pipeline(snap).liquidity.runway_days
    assert snap.cash_balance == 117_000
    assert "Prestige Properties" in w.payments_unlocked


# ── Ledger storage ────────────────────────────────────────────────────

@pytest.fixture
def ledger(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "ledgeai.db")
    monkeypatch.setattr(db, "_engine", None)
    db.reset_to_golden()
    yield
    if db._engine:
        db._engine.dispose()


def test_golden_demo_matches_the_test_fixture(ledger):
    """The app's demo data and the data the tests check must be the same."""
    from core.repository import load_snapshot
    with db.get_session() as s:
        assert load_snapshot(s, today=TODAY) == make_fixture_snapshot()


def test_own_ledger_starts_clean_and_uses_today(ledger):
    from core.repository import is_demo, load_snapshot, start_own_ledger, update_costs
    with db.get_session() as s:
        assert is_demo(s)
        start_own_ledger(s, "Asha Traders", 200_000, [("Rent", 20_000, 1), ("Salaries", 40_000, 30)])
        snap = load_snapshot(s, today=TODAY)
        assert not is_demo(s)
        assert (snap.as_of, snap.company_name, snap.monthly_costs) == (TODAY, "Asha Traders", 60_000)
        assert snap.receivables == snap.payables == snap.payment_history == snap.monthly_history == ()
        assert not run_pipeline(snap).liquidity.is_fallback
        s.execute(sa.text("INSERT INTO clients (name) VALUES ('Keep me')"))
        update_costs(s, [("Rent", 25_000, 1)])
        assert load_snapshot(s, today=TODAY).monthly_costs == 25_000
        assert s.execute(sa.text("SELECT COUNT(*) FROM clients")).scalar() == 1


@pytest.mark.parametrize("costs", [[], [("Rent", 0, 1)], [("Rent", 100, 32)], [("", 100, 1)]])
def test_own_ledger_rejects_bad_costs_without_losing_data(ledger, costs):
    from core.repository import is_demo, start_own_ledger
    with db.get_session() as s:
        with pytest.raises(ValueError):
            start_own_ledger(s, "X", 1000, costs)
        assert is_demo(s)


def test_ledger_from_an_older_version_is_upgraded(tmp_path, monkeypatch):
    from core.repository import load_snapshot
    path = tmp_path / "old.db"
    con = sqlite3.connect(path)
    con.executescript("""
        CREATE TABLE company (id INTEGER PRIMARY KEY, cash_balance TEXT NOT NULL);
        INSERT INTO company VALUES (1, '5000');
        CREATE TABLE clients (id INTEGER PRIMARY KEY, name TEXT UNIQUE, contact TEXT);
        CREATE TABLE receivables (id INTEGER PRIMARY KEY, client_id, amount, issue_date, terms_days, paid_date);
        CREATE TABLE payables (id INTEGER PRIMARY KEY, payee, amount, due_date, category, flexible);
        CREATE TABLE payment_history (id INTEGER PRIMARY KEY, client_id, days_to_pay);
        CREATE TABLE monthly_history (month TEXT PRIMARY KEY, net_flow TEXT);
    """)
    con.close()
    monkeypatch.setattr(db, "DB_PATH", path)
    monkeypatch.setattr(db, "_engine", None)
    with db.get_session() as s:
        snap = load_snapshot(s)
    assert (snap.cash_balance, snap.as_of, snap.monthly_costs) == (5000, date(2026, 7, 18), 169_500)
    db._engine.dispose()


def test_reminder_is_signed_by_the_actual_business():
    from llm.fallbacks import email_fallback
    mail = email_fallback(run_pipeline(_snap(company_name="Asha Traders")), "Apex Builders")
    assert "Asha Traders" in mail["body"] and "Asha Traders" in mail["whatsapp"]
    assert "Priya" not in str(mail)


def test_prepared_ai_text_is_found_by_the_app(tmp_path, monkeypatch):
    import llm.cache as cache
    from warm_cache import warm

    class FakeModel:
        def __init__(self, reply):
            self.reply = reply

        def generate(self, messages, schema=None):
            return self.reply

    monkeypatch.setattr(cache, "CACHE_DB", tmp_path / "cache.db")
    result = run_pipeline(make_fixture_snapshot())
    key = cache.cache_key(result.snapshot_hash, "dashboard")
    assert warm(result, FakeModel('{"headline": "Pay ₹9,99,999"}')).startswith("rejected")
    assert cache.get(key) is None
    assert warm(result, FakeModel('{"headline": "Apex owes ₹1,85,000"}')) == "stored"
    assert cache.get(key)


# Days a real shop took to pay its suppliers, from payment dates written on the invoices
REAL_DELAYS = (108, 59, 39, 142, 206, 8, 91, 58, 45, 48, 116)


@pytest.mark.parametrize("history", [REAL_DELAYS, REAL_DELAYS[:1], ()])
def test_long_overdue_is_flagged_even_if_the_customer_is_always_irregular(history):
    from datetime import timedelta
    from core.schemas import PaymentRecord, Receivable
    from engine.anomaly import detect_anomalies
    base = make_fixture_snapshot()

    def severity(overdue):
        found = detect_anomalies(base.model_copy(update=dict(
            receivables=(Receivable(client="B", amount=1000.0, terms_days=30,
                                    issue_date=base.as_of - timedelta(days=30 + overdue)),),
            payment_history=tuple(PaymentRecord(client="B", days_to_pay=d) for d in history)))).anomalies[0]
        return found.severity, found.why

    assert severity(45)[0] != "ANOMALY"
    assert severity(46) == ("ANOMALY", "it is 46 days past the due date")


def test_uploaded_csv_can_be_read_again():
    """Streamlit hands back the same file object after a button click."""
    from io import BytesIO
    from data.csv_import import parse_csv
    upload = BytesIO(b"client,amount,date\nRavi Stores,85000,01/12/2026\n")
    assert parse_csv(upload) == parse_csv(upload)
    assert len(parse_csv(upload)[0]) == 1


# ── Average collection time (DSO) ─────────────────────────────────────

def _months(*received):
    return tuple({"month": f"2026-{i:02d}", "net_flow": 100.0, "money_in": m}
                 for i, m in enumerate(received, 1))


def _dso(**changes):
    owed = (Receivable(client="C", amount=60_000.0, issue_date=date(2026, 6, 28)),)
    return run_pipeline(_snap(as_of=date(2026, 7, 18), receivables=owed, **changes)).liquidity.dso_days


def test_collection_time_compares_money_owed_with_money_received():
    assert _dso(monthly_history=_months(40_000.0, 80_000.0)) == 30


def test_unfinished_and_old_months_do_not_distort_collection_time():
    history = ({"month": "2025-12", "net_flow": 0.0, "money_in": 9e6},) + _months(*[60_000.0] * 6, 5.0)
    assert _dso(monthly_history=history) == 30


def test_net_flow_alone_is_never_treated_as_sales():
    """Without money-in figures, use the age of open invoices."""
    assert _dso(monthly_history=({"month": "2026-06", "net_flow": 10.0},)) == 20


def test_statement_money_in_reaches_the_snapshot(ledger):
    from core.repository import load_snapshot
    from data.bank_statement import _aggregate_money_in, _aggregate_monthly, _parse_transactions, update_db_from_statement
    rows = _parse_transactions(
        "01/11/2026 OPENING 50,000.00 50,000.00\n"
        "05/11/2026 RECEIVED 20,000.00 70,000.00\n"
        "09/11/2026 RENT 15,000.00 55,000.00\n")
    assert _aggregate_money_in(rows) == {"2026-11": 20_000}
    with db.get_session() as s:
        update_db_from_statement(s, {
            "monthly_flows": _aggregate_monthly(rows), "money_in": _aggregate_money_in(rows)})
        [m] = [m for m in load_snapshot(s).monthly_history if m.month == "2026-11"]
    assert m.money_in == 20_000


# ── Short runway is always critical ───────────────────────────────────

@pytest.mark.parametrize("days,critical", [(0, True), (14.9, True), (15, False), (20, False)])
def test_under_15_days_of_cash_is_critical_whatever_the_score(days, critical):
    # No invoices or bills, so every other part of the score is good
    snap = _snap(receivables=(), payables=(), monthly_costs=300_000.0,
                 cash_balance=50_000.0 + 10_000 * days)
    liq = run_pipeline(snap).liquidity
    assert liq.risk_score >= 25
    assert (liq.risk_level == "CRITICAL") is critical
    assert liq.short_runway is critical


def test_first_launch_opens_the_sample_and_never_replaces_a_ledger(tmp_path, monkeypatch):
    import sqlite3
    import core.db as db
    for name, before in (("missing", None), ("empty", ""), ("other", "CREATE TABLE mine (x)")):
        path = tmp_path / f"{name}.db"
        if before is not None:
            conn = sqlite3.connect(path)
            conn.execute(before) if before else path.touch()
            conn.commit()
            conn.close()
        monkeypatch.setattr(db, "DB_PATH", path)
        monkeypatch.setattr(db, "_engine", None)
        db._start_with_sample()
        conn = sqlite3.connect(path)
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        conn.close()
        assert ("company" in tables) is (name != "other")
        assert ("mine" in tables) is (name == "other")
