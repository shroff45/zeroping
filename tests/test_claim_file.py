"""Claim file: ZIP contents, safe names, refusals and the PDF summary."""

import hashlib
import io
import re
import zipfile
from datetime import date, datetime, timedelta

import pytest
from pypdf import PdfReader

from core.recovery import (
    CaseDocument, CaseEvent, CaseFacts, CaseInvoice, DocumentCheck, Eligibility,
    Enterprise, InterestLine, InterestResult, RecoveryCase,
)
from engine.claim_file import build_claim_file

HINDI = "नमस्ते, कृपया भुगतान करें।"
READY = DocumentCheck(present=("invoice", "purchase_order"), ready=True, warnings=("Delivery proof has no signature.",))
ELIGIBLE = Eligibility(
    status="appears_eligible", pay_by=date(2026, 6, 13), rules_version="test-rules-1",
    reasons=("Supplier is a micro enterprise — ₹1,85,000 is overdue.",),
    caveats=("Confirm the buyer’s “acceptance” date.",),
)


def doc(id, kind, filename, data, **fields):
    return CaseDocument(id=id, kind=kind, filename=filename, text="", fields=fields,
                        sha256=hashlib.sha256(data).hexdigest())


def interest(n=2, principal=185000.0):
    lines = tuple(InterestLine(start=date(2026, 6, 14) + timedelta(days=30 * i), end=date(2026, 7, 13) + timedelta(days=30 * i),
                               opening=principal + i * 1000, annual_rate_pct=16.5, interest=1000.25) for i in range(n))
    return InterestResult(principal=principal, from_date=lines[0].start, to_date=lines[-1].end, lines=lines,
                          interest=1000.25 * n, total=principal + 1000.25 * n, caveats=("Confirm the bank rate.",))


FILES = {1: b"po bytes", 2: b"invoice bytes"}


def case(**changes):
    base = dict(
        as_of=date(2026, 7, 18),
        enterprise=Enterprise(name="Priya Designs", udyam_number="UDYAM-TN-00-0000000", size="micro", activity="services"),
        invoice=CaseInvoice(id=1, client="Apex Builders", amount=185000.0, issue_date=date(2026, 5, 14)),
        facts=CaseFacts(delivery_date=date(2026, 5, 15), written_terms=True, disputed=False),
        documents=(doc(1, "purchase_order", "po.pdf", FILES[1], po_no="PO-9"),
                   doc(2, "invoice", "inv 7.pdf", FILES[2], invoice_no="INV-7")),
        events=(
            CaseEvent(at=datetime(2026, 7, 1, 9), kind="reminder_approved",
                      detail={"stage": "polite", "language": "hi", "subject": "भुगतान", "body": HINDI}),
            CaseEvent(at=datetime(2026, 7, 1, 10), kind="reminder_sent", detail={"stage": "polite", "language": "hi"}),
            CaseEvent(at=datetime(2026, 7, 3, 10), kind="reply_received", detail={"text": "Will pay soon"}),
        ),
    )
    return RecoveryCase(**{**base, **changes})


def build(c=None, check=READY, eligibility=ELIGIBLE, i=None, files=FILES):
    return build_claim_file(c or case(), check, eligibility, i, files)


def opened(data):
    return zipfile.ZipFile(io.BytesIO(data))


def pdf_text(data):
    pages = PdfReader(io.BytesIO(opened(data).read("00_Claim_Summary.pdf"))).pages
    return re.sub(r"\s+", " ", " ".join(p.extract_text() for p in pages)), len(pages)


def test_zip_has_the_files_in_order_and_unchanged():
    z = opened(build())
    assert z.namelist() == ["00_Claim_Summary.pdf", "01_Invoice_inv_7.pdf", "02_Purchase_Order_po.pdf",
                            "90_Reminders_Sent.txt", "99_File_List.txt"]
    assert z.read("01_Invoice_inv_7.pdf") == FILES[2]
    listing = z.read("99_File_List.txt").decode()
    for name in z.namelist()[:-1]:
        assert f"{name}\n  SHA-256: {hashlib.sha256(z.read(name)).hexdigest()}" in listing
    assert "Original name: inv 7.pdf" in listing


def test_same_case_gives_same_bytes(monkeypatch):
    first = build(i=interest())
    import time
    now = time.time()
    monkeypatch.setattr(time, "time", lambda: now + 90_000)
    assert build(i=interest()) == first
    z = opened(first)
    assert {i.date_time for i in z.infolist()} == {(2026, 7, 18, 0, 0, 0)}
    created = PdfReader(io.BytesIO(z.read("00_Claim_Summary.pdf"))).metadata.creation_date
    assert created.date() == date(2026, 7, 18)


def test_pdf_says_everything():
    text, pages = pdf_text(build(i=interest()))
    for part in (
        "Draft claim summary for professional review", "not legal advice", "not been filed anywhere",
        "Priya Designs", "UDYAM-TN-00-0000000", "Micro", "Services", "Apex Builders", "INV-7", "PO-9",
        "14 May 2026", "15 May 2026", "13 Jun 2026", "Last day to pay", "Reminder sent: Polite, Hindi",
        "Will pay soon", "Rs. 1,85,000.00", "Rs. 2,000.50", "Rs. 1,87,000.50", "16.5%",
        "micro enterprise - Rs. 1,85,000 is overdue", "Confirm the buyer's \"acceptance\" date.",
        "Confirm the bank rate.", "Delivery proof has no signature.", "test-rules-1",
        "01_Invoice_inv_7.pdf", "Reviewed by", "Date", "Signature",
    ):
        assert part in text, part
    assert pages <= 3
    assert "Interest was not calculated" not in text


def test_timeline_is_in_date_order():
    text, _ = pdf_text(build())
    timeline = text[text.index("What happened"):]
    spots = [timeline.index(p) for p in ("Invoice issued", "Goods accepted", "Last day to pay", "Reminder sent", "Reply received")]
    assert spots == sorted(spots)


def test_no_interest_is_said_plainly():
    assert "Interest was not calculated." in pdf_text(build())[0]


def test_reminder_file_keeps_hindi_and_only_lists_sent_ones():
    text = opened(build()).read("90_Reminders_Sent.txt").decode("utf-8")
    assert HINDI in text and "Will pay soon" in text and "approved on 01 Jul 2026" in text
    approved_only = case(events=case().events[:1])
    text = opened(build(approved_only)).read("90_Reminders_Sent.txt").decode()
    assert HINDI not in text and "No reminder is recorded as sent." in text


def test_reminder_wording_never_comes_from_another_stage():
    sent = CaseEvent(at=datetime(2026, 7, 5), kind="reminder_sent", detail={"stage": "firm", "language": "hi"})
    text = opened(build(case(events=(case().events[0], sent)))).read("90_Reminders_Sent.txt").decode()
    assert HINDI not in text and "The wording was not saved." in text


def test_events_with_and_without_time_zone():
    events = (CaseEvent(at="2026-07-02T10:00:00+05:30", kind="reminder_sent", detail={}), *case().events)
    assert "Stage not recorded" in pdf_text(build(case(events=events)))[0]


def test_hindi_names():
    c = case(enterprise=Enterprise(name="प्रिया डिज़ाइन्स"),
             invoice=CaseInvoice(id=1, client="श्री Traders", amount=185000, issue_date=date(2026, 5, 14)))
    data = build(c)
    text, _ = pdf_text(data)
    assert "[text not in English script] Traders" in text and "exact name in 99_File_List.txt" in text
    listing = opened(data).read("99_File_List.txt").decode()
    assert "प्रिया डिज़ाइन्स" in listing and "श्री Traders" in listing


@pytest.mark.parametrize("bad", [
    "../../etc/passwd", "..\\..\\evil.pdf", "/abs/x.pdf", "a\x00b\n.pdf", "चालान.pdf", "", "...", ".pdf",
    "x" * 500 + ".pdf", 'a<b>:"|?*.pdf', "inv\u202efdp.exe", "a.b/..", "CON",
])
def test_untrusted_names_are_made_safe(bad):
    c = case(documents=tuple(doc(i, "invoice", bad, b"same") for i in (1, 2)))
    z = opened(build(c, files={1: b"same", 2: b"same"}))
    names = z.namelist()
    assert len(set(n.lower() for n in names)) == len(names) == 5
    for name in names:
        assert re.fullmatch(r"\d\d_[A-Za-z0-9_-]+(\.[a-z0-9]+)?", name) and len(name) <= 100
    assert len(z.read("99_File_List.txt").decode().splitlines()) == 19     # a name cannot add lines


@pytest.mark.parametrize("files", [{1: b"po bytes"}, {1: b"po bytes", 2: b"tampered"}])
def test_missing_or_changed_file_is_refused(files):
    with pytest.raises(ValueError, match="inv 7.pdf"):
        build(files=files)


def test_refusals_give_the_reason():
    with pytest.raises(ValueError, match="(?s)not ready.*delivery proof.*Amounts differ"):
        build(check=DocumentCheck(missing=("delivery_proof",), problems=("Amounts differ",)))
    with pytest.raises(ValueError, match="(?s)not appear to qualify.*Trader"):
        build(eligibility=Eligibility(status="appears_ineligible", reasons=("Trader",)))
    with pytest.raises(ValueError, match="(?s)When was it delivered\\?.*Any dispute\\?"):
        build(eligibility=Eligibility(status="needs_information", questions=("When was it delivered?", "Any dispute?")))
    with pytest.raises(ValueError, match="different amount"):
        build(i=interest(principal=100.0))


def big_case():
    """Long names, many documents, reminders and replies."""
    docs = tuple(doc(i, ("invoice", "messages", "other")[i % 3], f"scan {'long ' * 20}{i}.pdf", str(i).encode()) for i in range(1, 26))
    events = tuple(CaseEvent(at=datetime(2026, 7, i), kind="reminder_sent" if i % 2 else "reply_received",
                             detail={"stage": "firm", "language": "en", "text": "We will pay next week. " * 20}) for i in range(1, 13))
    c = case(documents=docs, events=events,
             enterprise=Enterprise(name="Priya Designs and Interior Contracting Services " * 5, udyam_number="U" * 150),
             invoice=CaseInvoice(id=1, client="W" * 400, amount=123456789.5, issue_date=date(2026, 5, 14)))
    e = ELIGIBLE.model_copy(update={"reasons": ("A long reason that must wrap. " * 12,) * 6, "caveats": tuple(f"Caveat {i}. " * 15 for i in range(12))})
    return c, READY, e, interest(40, 123456789.5), {i: str(i).encode() for i in range(1, 26)}


def test_big_case_loses_nothing():
    data = build_claim_file(*big_case())
    text, pages = pdf_text(data)
    assert pages > 3
    assert all(f"Caveat {i}." in text for i in range(12))
    assert text.count("16.5%") == 40
    assert all(name in text.replace(" ", "") for name in opened(data).namelist() if "01" <= name[:2] < "90")
    assert f"Page {pages} of {pages}" in text


def test_two_years_of_monthly_interest_fits_three_pages():
    assert pdf_text(build(i=interest(24)))[1] <= 3


def test_markup_in_names_is_shown_as_typed():
    c = case(invoice=CaseInvoice(id=1, client="**Apex** <b>& Co</b>", amount=185000, issue_date=date(2026, 5, 14)))
    assert "**Apex** <b>& Co</b>" in pdf_text(build(c))[0]
