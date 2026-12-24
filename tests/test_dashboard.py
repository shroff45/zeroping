"""The dashboard page and the menus around it."""

import base64
import re
from datetime import date
from pathlib import Path

import pytest

import core.db as db
from core.pipeline import run_pipeline
from core.schemas import Receivable, make_fixture_snapshot
from engine.what_if import balance_if_paid
from tests.test_recovery_screen import click
from ui import dashboard, shell
from ui.styles import CUSTOM_CSS


def html(app):
    return " ".join(h.proto.body for h in app.get("html"))


def shown(app):
    """The one page the CSS does not hide."""
    hidden = set(re.findall(r"\.st-key-page_(\w+)", html(app)))
    [page] = ({p[0] for p in shell.PAGES} | {shell.MORE}) - hidden
    return page


def test_dashboard_shows_the_engines_own_figures(app):
    page = html(app)
    for words in ("12 days", "45 days if Apex Builders", "₹1,17,000", "₹2,33,000", "₹2,28,000",
                  "₹50,000", "Runs out 31 Jul", "Collect from Apex Builders", "35 days late"):
        assert words in page, words


@pytest.mark.parametrize("button, page", [
    ("nav_forecast", "forecast"), ("tab_bills", "bills"), ("dash_menu", "more"), ("dash_see_all", "bills"),
    ("quick_invoice", "invoices"), ("quick_bill", "bills"), ("quick_reminder", "recovery"),
    ("quick_claim", "recovery"), ("dash_remind", "recovery"),
])
def test_every_dashboard_button_opens_a_page(app, button, page):
    assert shown(app) == "dashboard"
    assert shown(click(app, button)) == page


def test_other_pages_stay_loaded_so_typing_is_not_lost(app):
    """The browser keeps unsaved form text only while its page is still there."""
    click(app, "nav_bills")
    assert any(t.label == "WhatsApp message" for t in app.text_area)


def test_reminder_link_opens_the_customer_it_names(app):
    app.selectbox(key="recovery_invoice").select_index(1).run()
    click(app, "dash_remind")
    with db.get_session() as s:
        from core.ledger import open_invoices
        clients = {i.id: i.client for i in open_invoices(s)}
    assert clients[app.selectbox(key="recovery_invoice").value] == "Apex Builders"


def test_shorter_range_leaves_out_what_happens_later(app):
    app.session_state["cash_range"] = "1W"
    app.run()
    assert not app.exception and "Runs out" not in html(app)


def test_dotted_line_matches_the_what_if_result():
    snap = make_fixture_snapshot()
    paid = balance_if_paid(snap, "Apex Builders")
    assert len(paid) == 90 and paid[0] - run_pipeline(snap).projection.daily_expected[0] == 185_000


def test_names_cannot_inject_html():
    bad = '<img src=x onerror=alert(1)>'
    snap = make_fixture_snapshot()
    first = snap.payables[0].model_copy(update={"payee": bad})
    snap = snap.model_copy(update={"payables": (first,) + snap.payables[1:], "receivables": (
        Receivable(client=bad, amount=9e4, issue_date=date(2026, 1, 1)),)})
    result = run_pipeline(snap)
    line = result.projection.daily_expected
    page = (dashboard._priorities_html(dashboard._priorities(result))
            + dashboard._calendar_html(snap.as_of, [(first.due_date, bad)])
            + dashboard._chart_html(line, line, snap.as_of, 13, bad))
    assert "&lt;img" in page and "<img src=x" not in page


def test_two_bills_on_one_day_are_both_named():
    day = date(2026, 7, 20)
    assert "Due: Rent, Phone" in dashboard._calendar_html(date(2026, 7, 18), [(day, "Rent"), (day, "Phone")])


@pytest.mark.parametrize("values", [(0.0,) * 7, (5.0,) * 7, (-5.0,) * 7])
def test_chart_draws_flat_balances(values):
    page = dashboard._chart_html(values, (), date(2026, 7, 18), None, "")
    svg = base64.b64decode(re.search(r"base64,([^\"]+)", page)[1]).decode()
    assert "nan" not in svg and "inf" not in svg


def test_business_with_nothing_owed_and_no_bills(app):
    from core.repository import start_own_ledger
    with db.get_session() as s:
        start_own_ledger(s, "Shop <b>One</b>", 5000.0, [("Rent", 1000.0, 1)])
    click(app, "btn_analyse")
    page = html(app)
    assert "Nobody is late" in page and "No open bills" in page and "Nothing needs you today" in page
    assert "Shop &lt;b&gt;One" in page and "Apex" not in page


def test_look_needs_no_internet_and_its_files_exist():
    root = Path(__file__).parent.parent
    everything = CUSTOM_CSS + dashboard.COVER
    assert "http" not in everything and "@import" not in everything
    files = re.findall(r"url\(app/static/([^)]+)\)", everything)
    assert len(files) == 5 and all((root / "static" / f).is_file() for f in files)


def test_dashboard_stops_offering_a_reminder_that_was_sent(app):
    from core.case_store import add_event
    from core.ledger import open_invoices
    assert "Your reminder is ready" in html(app)
    for kind, words in (("reminder_sent", "You reminded Apex Builders"), ("reply_received", "Apex Builders replied"),
                        ("claim_prepared", "The claim file for Apex Builders is ready")):
        with db.get_session() as s:
            [inv] = [i for i in open_invoices(s) if i.client == "Apex Builders"]
            add_event(s, inv.id, kind, {})
        app.run()
        assert not app.exception and words in html(app) and "Your reminder is ready" not in html(app)


def test_slower_than_usual_but_not_due_is_not_called_late():
    snap = make_fixture_snapshot()
    slow = [r.model_copy(update={"terms_days": 90}) for r in snap.receivables if r.client == "Apex Builders"]
    rows = dashboard._priorities(run_pipeline(snap.model_copy(update={"receivables": tuple(slow)})))
    assert rows[0][0] == "Check with Apex Builders" and rows[0][2] == "Not due yet"


def test_analyse_does_not_wait_for_the_ai(app, monkeypatch):
    from llm.backend import OllamaBackend
    calls = []
    monkeypatch.setattr(OllamaBackend, "health", lambda self: True)
    monkeypatch.setattr(OllamaBackend, "generate", lambda self, *a, **k: calls.append(1))
    click(app, "btn_analyse")
    assert not calls and shown(app) == "dashboard"
    click(app, "btn_regen")
    assert calls and not app.exception


def test_cash_below_the_buffer_is_not_called_zero_days():
    result = run_pipeline(make_fixture_snapshot().model_copy(update={"cash_balance": 40_000.0}))
    title, big, _ = dashboard._cash_words(result)
    assert result.liquidity.runway_days == 0 and result.projection.crossover_day > 0
    assert title == "Below your safety buffer" and big.startswith(str(result.projection.crossover_day))


def test_bank_statement_updates_the_dashboard(app):
    data = (Path(__file__).parent.parent / "test_files" / "4_bank_statement.pdf").read_bytes()
    app.file_uploader(key="bank_pdf_upload").upload("s.pdf", data, "application/pdf").run()
    click(app, "confirm_upload_s.pdf")
    assert any("Cash in bank is now ₹1,30,000" in m.value for m in app.success)
    assert "₹1,30,000" in html(app)
