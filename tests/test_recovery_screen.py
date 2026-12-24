"""The Recovery tab, driven through the real app."""

import io
import zipfile
from urllib.parse import unquote

import core.db as db
from core.case_store import document_bytes, load_case
from core.ledger import import_invoices, mark_invoice_paid, open_invoices
from datetime import date


def click(app, key=None, label=None):
    [b] = [b for b in app.button if (b.key == key if key else b.label == label)]
    b.click().run()
    assert not app.exception
    return app


def case():
    with db.get_session() as s:
        return load_case(s, 1)


def text(app):
    return " ".join(m.value for kind in ("markdown", "caption", "info", "warning") for m in app.get(kind))


def answer(app, written="Yes", disputed="No"):
    [t] = [r for r in app.radio if "agreed in writing" in r.label]
    [d] = [r for r in app.radio if "objected" in r.label]
    t.set_value({"Yes": True, "No": False}[written])
    d.set_value({"Yes": True, "No": False}[disputed])
    return click(app, label="Save answers")


def links(app):
    return " ".join(unquote(m.value) for m in app.markdown if "href" in m.value)


def test_from_late_invoice_to_claim_file(app):
    assert "Start with Apex Builders" in text(app)
    click(app, "sample_docs")
    assert "Add the purchase order." in text(app)
    click(app, "sample_po")
    assert "Add the purchase order." not in text(app)

    answer(app)
    assert case().facts.delivery_date == date(2026, 5, 14)      # suggested from the delivery proof
    assert not [b for b in app.button if b.key == "claim_go"]   # reminders are not finished

    app.checkbox(key="claim_early_1").check().run()
    click(app, "claim_go")
    assert case().events[-1].kind == "claim_prepared"

    # What the owner downloads
    from agent.recovery_agent import run
    from engine.claim_file import build_claim_file
    state = run(case())
    with db.get_session() as s:
        data = build_claim_file(case(), state.documents, state.eligibility, state.interest, document_bytes(s, 1))
    names = zipfile.ZipFile(io.BytesIO(data)).namelist()
    assert names[0] == "00_Claim_Summary.pdf" and len(names) == 7
    assert round(state.interest.total, 2) == 187_876.49


def test_only_the_approved_wording_can_be_sent(app):
    assert links(app) == ""
    [wa] = [t for t in app.text_area if t.label == "WhatsApp message"]
    wa.set_value("Hello Apex, please pay ₹1,95,000.")
    click(app, label="✅ Approve wording")
    assert "please pay ₹1,95,000" in links(app)
    assert "1,95,000" in " ".join(w.value for w in app.warning)     # not this customer's amount
    assert case().events[-1].kind == "reminder_approved"

    click(app, "sent_whatsapp")
    sent = case().events[-1]
    assert (sent.kind, sent.detail["channel"], sent.detail["stage"]) == ("reminder_sent", "whatsapp", "polite")
    assert links(app) == ""                                         # wait before the next one
    assert "Wait until" in text(app)


def test_hindi_reminder(app):
    app.radio(key="lang_1").set_value("hi").run()
    assert not app.exception
    [body] = [t for t in app.text_area if t.label == "Email body"]
    assert "नमस्कार" in body.value and "₹1,85,000" in body.value


def test_disputed_invoice_stops_reminders_and_claim(app):
    click(app, "sample_docs"); click(app, "sample_po")
    answer(app, disputed="Yes")
    assert not [b for b in app.button if b.label == "✅ Approve wording"]
    assert not [b for b in app.button if b.key == "claim_go"]


def test_nothing_late(app):
    with db.get_session() as s:
        for i in open_invoices(s):
            mark_invoice_paid(s, i.id, date(2026, 7, 18), to_cash=False)
        import_invoices(s, [{"client": "New", "amount": 10.0, "issue_date": date(2026, 7, 17),
                             "terms_days": 30, "paid_date": None}])
    app.button(key="btn_analyse").click().run()
    assert not app.exception
    assert "No open invoice is past its due date." in text(app)


def test_order_before_gst_is_a_warning_not_a_problem():
    from core.recovery import CaseDocument, CaseInvoice, Enterprise, RecoveryCase
    from engine.document_check import check_documents
    def check(ordered):
        doc = lambda i, kind, amount: CaseDocument(
            id=i, kind=kind, text="", filename=f"{kind}.pdf", sha256=str(i), fields={"amount": amount})
        return check_documents(RecoveryCase(
            as_of=date(2026, 7, 18), enterprise=Enterprise(name="P"),
            invoice=CaseInvoice(id=1, client="C", amount=118_000, issue_date=date(2026, 5, 14)),
            documents=(doc(1, "invoice", 118_000.0), doc(2, "purchase_order", ordered))))
    assert not check(100_000.0).problems and "18% GST" in " ".join(check(100_000.0).warnings)
    assert check(101_000.0).problems


def test_owner_can_correct_a_misread_document():
    from streamlit.testing.v1 import AppTest

    def page():
        import streamlit as st
        from ui.recovery import _correct_fields
        st.session_state.out = None
        try:
            st.session_state.out = _correct_fields("purchase_order", {"amount": 5.0, "client": "X"}, "v")
        except ValueError as e:
            st.error(str(e))

    at = AppTest.from_function(page).run()
    box = {t.label: t for t in at.text_input}
    box["Total amount"].set_value("₹1,85,000"); box["Customer"].set_value("")
    box["Order date"].set_value("2026-05-01"); at.run()
    assert not at.exception
    assert at.session_state.out == {"amount": 185000.0, "po_date": "2026-05-01"}
    [when] = [t for t in at.text_input if t.label == "Order date"]
    when.set_value("1st May").run()
    assert "Order date is not valid" in at.error[0].value


def test_business_details_are_saved_and_used(app):
    from core.case_store import load_enterprise
    [size] = [s for s in app.selectbox if s.label == "Size"]
    size.set_value("medium")
    [buffer] = [n for n in app.number_input if n.label == "Safety buffer (₹)"]
    buffer.set_value(20_000.0)
    click(app, label="Save details")
    with db.get_session() as s:
        assert load_enterprise(s).size == "medium"
    assert app.session_state.result.snapshot.min_buffer == 20_000
