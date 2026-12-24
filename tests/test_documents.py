# tests/test_documents.py
# Reading case documents, checking them against the ledger, and the demo samples.

from __future__ import annotations

import subprocess
import sys
from datetime import date

import pytest
from fpdf import FPDF

import core.db as db
from core.case_store import add_document, load_case
from core.ledger import open_invoices
from core.recovery import (
    CaseDocument, CaseFacts, CaseInvoice, Enterprise, ParsedDocument, RecoveryCase,
)
from data.documents import MAX_BYTES, read_document, read_invoice
from data.sample_case import sample_documents, sample_purchase_order
from engine.document_check import check_documents, same_client, suggest_facts

INVOICE = """Priya Designs
TAX INVOICE (Original for Recipient)
Invoice No: PD/014   Date: 14/05/2026
PO No: AB-118 dated 02/05/2026
Bill To:
M/s Apex Builders Pvt. Ltd.
Sub Total 1,56,780.00
Total Tax 28,220.00
Grand Total Rs. 1,85,000.00
Payment terms: 30 days
"""
CHALLAN = """Priya Designs
DELIVERY CHALLAN
Challan No: DC-9   Challan Date: 13/05/2026
Against Invoice No: PD/014
PO No: AB-118
Deliver To: Apex Builders
Received on: 14/05/2026
"""
ORDER = """Apex Builders
PURCHASE ORDER
PO No: AB-118
Date: 2 May 2026
Vendor: Priya Designs
Bill To: Apex Builders
Delivery Date: 20/05/2026
Total: Rs. 1,85,000/-
"""


def read(text: str, name: str = "file.txt") -> ParsedDocument:
    return read_document(name, text.encode("utf-8"))


def pdf(text: str) -> bytes:
    p = FPDF()
    p.add_page()
    p.set_font("Helvetica", size=11)
    p.multi_cell(0, 6, text)
    return bytes(p.output())


# ── Type of document ──────────────────────────────────────────────────

@pytest.mark.parametrize("text,kind", [(INVOICE, "invoice"), (CHALLAN, "delivery_proof"), (ORDER, "purchase_order")])
def test_type_comes_from_the_title_not_from_numbers_mentioned(text, kind):
    assert read(text, "purchase order invoice challan.txt").kind == kind
    assert read_document("scan.pdf", pdf(text)).kind == kind


@pytest.mark.parametrize("title", [
    "GOODS RECEIPT NOTE", "E-Way Bill", "Work Completion Certificate", "Priya Designs DELIVERY CHALLAN",
])
def test_delivery_proof_titles(title):
    assert read(f"{title}\nInvoice No: PD/014\nPurchase Order No: AB-118\n").kind == "delivery_proof"


@pytest.mark.parametrize("title", ["PROFORMA INVOICE", "Quotation", "CREDIT NOTE"])
def test_look_alikes_are_not_invoices(title):
    doc = read(INVOICE.replace("TAX INVOICE (Original for Recipient)", title))
    assert doc.kind == "other" and doc.warnings


def test_type_without_a_title_is_flagged():
    doc = read("Invoice No: 7\nBill To: Apex Builders\nPO No: 118\nBank details IFSC\nTotal: 500\n")
    assert doc.kind == "invoice"
    assert any("title" in w for w in doc.warnings)


def test_combined_invoice_and_challan_is_flagged():
    doc = read(INVOICE.replace("TAX INVOICE (Original for Recipient)", "Tax Invoice cum Delivery Challan"))
    assert doc.kind == "invoice"
    assert any("delivery" in w for w in doc.warnings)


def test_eway_bill_warns_it_does_not_prove_receipt():
    assert any("received" in w for w in read("E-WAY BILL\nE-Way Bill No: 1234\n").warnings)


def test_plain_text_with_no_clues_is_other():
    doc = read("remember to buy tea")
    assert doc.kind == "other" and doc.warnings


# ── Fields ────────────────────────────────────────────────────────────

def test_invoice_fields():
    assert read(INVOICE).fields == {
        "invoice_no": "PD/014", "po_no": "AB-118", "client": "Apex Builders Pvt. Ltd.",
        "amount": 185000.0, "issue_date": "2026-05-14", "po_date": "2026-05-02", "terms_days": 30,
    }
    assert read(INVOICE).warnings == ()


def test_order_fields_ignore_the_promised_delivery_date():
    assert read(ORDER).fields == {
        "po_no": "AB-118", "client": "Apex Builders", "amount": 185000.0, "po_date": "2026-05-02",
    }


def test_delivery_fields():
    assert read(CHALLAN).fields == {
        "invoice_no": "PD/014", "po_no": "AB-118", "client": "Apex Builders", "delivery_date": "2026-05-14",
    }


def test_challan_date_is_not_taken_as_the_delivery_date():
    doc = read(CHALLAN.replace("Received on: 14/05/2026", ""))
    assert "delivery_date" not in doc.fields
    assert any("13 May 2026" in w and "received" in w for w in doc.warnings)


def test_no_date_is_ever_guessed():
    doc = read(INVOICE.replace("Date: 14/05/2026", ""))
    assert "issue_date" not in doc.fields
    assert any("invoice date" in w for w in doc.warnings)


def test_due_date_is_not_the_invoice_date():
    doc = read(INVOICE.replace("Date: 14/05/2026", "Due Date: 13/06/2026"))
    assert "issue_date" not in doc.fields


def test_terms_are_never_assumed():
    assert "terms_days" not in read(INVOICE.replace("Payment terms: 30 days", "")).fields
    assert "terms_days" not in read(INVOICE.replace("Payment terms: 30 days", "Goods return within 7 days")).fields


def test_terms_from_the_due_date():
    text = INVOICE.replace("Payment terms: 30 days", "Due Date: 13/06/2026")
    assert read(text).fields["terms_days"] == 30


@pytest.mark.parametrize("raw,iso", [
    ("14-05-2026", "2026-05-14"), ("14.05.2026", "2026-05-14"), ("14-May-26", "2026-05-14"),
    ("14th May 2026", "2026-05-14"), ("2026-05-14", "2026-05-14"), ("05/04/2026", "2026-04-05"),
    ("05/14/2026", None), ("31/02/2026", None),
])
def test_date_formats_are_day_first(raw, iso):
    assert read(INVOICE.replace("14/05/2026", raw)).fields.get("issue_date") == iso


@pytest.mark.parametrize("line,amount", [
    ("Grand Total ₹1,85,000", 185000.0), ("Total: 185000", 185000.0), ("Amount Payable INR 1,20,00,000.50", 12000000.5),
    ("Total 4 Nos Rs. 1,85,000.00", 185000.0), ("Grand Total\n1,85,000.00", 185000.0),
    ("Grand Total Rs 1.85 lakh", None), ("Grand Total USD 1,850.00", None), ("Total 4 185000", None),
    ("Total 1,000.00\nTotal 2,000.00", None),
])
def test_amounts(line, amount):
    assert read(INVOICE.replace("Grand Total Rs. 1,85,000.00", line)).fields.get("amount") == amount


def test_amount_is_the_labelled_total_not_the_largest_number():
    doc = read(INVOICE + "Our insurance cover is Rs. 50,00,000\n")
    assert doc.fields["amount"] == 185000.0


def test_conflicting_values_are_left_out():
    doc = read(CHALLAN + "Received on: 16/05/2026\n")
    assert "delivery_date" not in doc.fields
    assert any("more than one" in w for w in doc.warnings)


def test_partly_paid_invoice_shows_both_amounts():
    doc = read(INVOICE + "Balance Due Rs. 1,35,000\n")
    assert "amount" not in doc.fields
    assert any("₹1,85,000" in w and "₹1,35,000" in w for w in doc.warnings)


@pytest.mark.parametrize("block", [
    "Order Date\nInvoice Date\n02/05/2026\n14/05/2026\n", "Order Date Invoice Date\n02/05/2026 14/05/2026\n",
    "PO No: AB-118\nDate: 02/05/2026\n",
])
def test_date_that_could_belong_to_the_order_is_not_the_invoice_date(block):
    assert "issue_date" not in read("TAX INVOICE\nInvoice No: 5\n" + block).fields


def test_total_line_is_not_read_as_a_client():
    assert "client" not in read("TAX INVOICE\nTotal: Rs. 500\nTools and hardware\n").fields


# ── Messages ──────────────────────────────────────────────────────────

ANDROID = "14/05/26, 10:32 am - Ravi: Invoice sent for Rs. 1,85,000\n14/05/26, 10:40 am - Apex: Received the goods\n"
ANDROID_24H = "14/05/2026, 22:10 - Ravi: TAX INVOICE\n15/05/2026, 09:01 - Apex: ok\nsecond line\n"
IPHONE = "\u200e[14/05/26, 10:32:11\u202fAM] Ravi: Purchase order no 5\n[14/05/26, 10:33:00\u202fAM] Apex: ok\n"


@pytest.mark.parametrize("text", [ANDROID, ANDROID_24H, IPHONE])
def test_whatsapp_exports(text):
    doc = read(text, "WhatsApp Chat.txt")
    assert doc.kind == "messages"
    assert doc.fields == {}          # a chat is not proof of an amount or a date


def test_email_is_messages():
    raw = b"From: a@example.com\nTo: b@example.com\nSubject: Payment\nDate: Thu, 14 May 2026 10:00:00 +0530\n\nPlease pay.\n"
    doc = read_document("mail.eml", raw)
    assert doc.kind == "messages" and "Please pay." in doc.text and "Subject: Payment" in doc.text


# ── Files that cannot be read ─────────────────────────────────────────

def _blank_pdf() -> bytes:
    p = FPDF()
    p.add_page()
    return bytes(p.output())


@pytest.mark.parametrize("name,data", [
    ("photo.jpg", b"\xff\xd8\xff\xe0" + bytes(100)), ("photo.txt", b"\x89PNG\r\n\x1a\n" + bytes(100)),
    ("scan.pdf", _blank_pdf()), ("broken.pdf", b"%PDF-1.7 not really"), ("empty.pdf", b""), ("empty.txt", b""),
    ("bill.docx", b"PK\x03\x04" + bytes(100)), ("bad.eml", b"\xff\xfe\x00"), ("", b"\x00\x01"),
    ("big.txt", b"a" * (MAX_BYTES + 1)),
])
def test_unreadable_files_give_a_warning_and_never_raise(name, data):
    doc = read_document(name, data)
    assert doc.kind == "other" and doc.fields == {} and doc.warnings


def test_windows_text_encodings():
    assert read_document("a.txt", INVOICE.encode("utf-16")).fields["amount"] == 185000.0
    assert read_document("a.txt", INVOICE.replace("30 days", "30 days \x96").encode("latin-1")).kind == "invoice"


# ── Check against the ledger ──────────────────────────────────────────

def make_case(*docs, facts=CaseFacts(), **invoice) -> RecoveryCase:
    inv = {"id": 1, "client": "Apex Builders", "amount": 185000.0, "issue_date": date(2026, 5, 14), "terms_days": 30}
    return RecoveryCase(
        as_of=date(2026, 7, 18), enterprise=Enterprise(name="Priya Designs"),
        invoice=CaseInvoice(**{**inv, **invoice}), facts=facts,
        documents=tuple(
            CaseDocument(id=i, filename=n, sha256=str(i), **read(t, n).model_dump()) for i, (n, t) in enumerate(docs)),
    )


INV, PO, DC = ("inv.txt", INVOICE), ("po.txt", ORDER), ("dc.txt", CHALLAN)


def only_problem(case) -> str:
    result = check_documents(case)
    assert not result.ready
    assert len(result.problems) == 1, result.problems
    return result.problems[0]


def test_complete_case_is_ready_even_without_messages():
    result = check_documents(make_case(INV, PO, DC))
    assert result.ready and result.problems == () and result.missing == ()
    assert result.present == ("invoice", "purchase_order", "delivery_proof")
    assert any("messages" in w.lower() for w in result.warnings)


def test_empty_case():
    result = check_documents(make_case())
    assert result.missing == ("invoice", "purchase_order", "delivery_proof") and not result.ready


def test_amount_differs_from_the_ledger():
    p = only_problem(make_case(INV, PO, DC, amount=180000.0))
    assert "inv.txt" in p and "₹1,85,000" in p and "₹1,80,000" in p


def test_rounding_to_the_rupee_is_not_a_problem():
    assert check_documents(make_case(INV, PO, DC, amount=185000.4)).ready


def test_client_differs_from_the_ledger():
    problems = check_documents(make_case(INV, client="Zenith Homes")).problems
    assert any("inv.txt" in p and "Zenith Homes" in p and "Apex Builders Pvt. Ltd." in p for p in problems)


def test_invoice_date_and_terms_differ_from_the_ledger():
    assert "14 May 2026" in only_problem(make_case(INV, PO, DC, issue_date=date(2026, 5, 10)))
    p = only_problem(make_case(INV, PO, DC, terms_days=45))
    assert "30 days" in p and "45 days" in p


def test_po_number_mismatch():
    p = only_problem(make_case(INV, ("po.txt", ORDER.replace("AB-118", "AB-999")),
                               ("dc.txt", CHALLAN.replace("PO No: AB-118", ""))))
    assert all(s in p for s in ("inv.txt", "po.txt", "AB-118", "AB-999"))


def test_po_number_ignores_punctuation_and_prefix():
    assert check_documents(make_case(INV, ("po.txt", ORDER.replace("AB-118", "PO/ab/118")), DC)).ready


def test_po_lower_than_the_invoice():
    p = only_problem(make_case(INV, ("po.txt", ORDER.replace("1,85,000", "1,50,000")), DC))
    assert all(s in p for s in ("inv.txt", "po.txt", "₹1,50,000", "₹1,85,000"))


def test_po_higher_than_the_invoice_is_fine():
    assert check_documents(make_case(INV, ("po.txt", ORDER.replace("1,85,000", "2,50,000")), DC)).ready


def test_extra_order_does_not_hide_or_cause_a_mismatch():
    extra = ("old.txt", ORDER.replace("AB-118", "AB-007").replace("1,85,000", "9,000"))
    assert check_documents(make_case(INV, extra, PO, DC)).ready


@pytest.mark.parametrize("received,expected", [("01/05/2026", "2 May 2026"), ("20/07/2026", "18 Jul 2026")])
def test_impossible_delivery_dates(received, expected):
    case = make_case(INV, PO, ("dc.txt", CHALLAN.replace("Received on: 14/05/2026", f"Received on: {received}")))
    p = only_problem(case)
    assert "dc.txt" in p and expected in p
    assert suggest_facts(case) == CaseFacts()


def test_challan_for_another_invoice():
    case = make_case(INV, PO, ("dc.txt", CHALLAN.replace("PD/014", "PD/099")))
    p = only_problem(case)
    assert "PD/099" in p and "PD/014" in p
    assert suggest_facts(case).delivery_date is None


def test_unread_fields_are_warned_once_with_the_file_name():
    result = check_documents(make_case(("inv.txt", INVOICE.replace("Grand Total Rs. 1,85,000.00", "")), PO, DC))
    assert result.ready
    assert len([w for w in result.warnings if "inv.txt" in w and "amount" in w]) == 1


def test_other_files_do_not_count_as_proof():
    result = check_documents(make_case(INV, PO, ("photo.txt", "tea")))
    assert result.missing == ("delivery_proof",)
    assert any("photo.txt" in w for w in result.warnings)


@pytest.mark.parametrize("a,b,same", [
    ("Apex Builders", "APEX BUILDERS PVT. LTD.", True), ("Apex Builders Private Limited", "Apex-Builders (P) Ltd", True),
    ("Apex Builders LLP", "M/s. Apex Builders", True), ("Shah & Sons", "Shah and Sons", True),
    ("S.K. Traders", "SK Traders", True), ("Apex Builders", "Apex Buildcon", False),
    ("कमल", "कमला", False), ("Pvt Ltd", "LLP", False),
])
def test_same_client(a, b, same):
    assert same_client(a, b) is same


# ── Suggested delivery date ───────────────────────────────────────────

def test_suggests_only_the_delivery_date():
    assert suggest_facts(make_case(INV, PO, DC)) == CaseFacts(delivery_date=date(2026, 5, 14))


def test_no_suggestion_when_deliveries_disagree_or_are_absent():
    second = ("dc2.txt", CHALLAN.replace("Received on: 14/05/2026", "Received on: 16/05/2026"))
    undated = ("dc3.txt", CHALLAN.replace("Received on: 14/05/2026", ""))
    assert suggest_facts(make_case(INV, PO, DC, second)).delivery_date is None
    assert suggest_facts(make_case(INV, PO, DC, undated)).delivery_date is None
    assert suggest_facts(make_case(INV, PO)).delivery_date is None


def test_confirmed_delivery_date_that_differs_is_warned():
    result = check_documents(make_case(INV, PO, DC, facts=CaseFacts(delivery_date=date(2026, 5, 20))))
    assert any("20 May 2026" in w and "14 May 2026" in w for w in result.warnings)


# ── Demo samples ──────────────────────────────────────────────────────

def _sample_case(files) -> RecoveryCase:
    return make_case().model_copy(update={"documents": tuple(
        CaseDocument(id=i, filename=n, sha256=str(i), **read_document(n, d).model_dump())
        for i, (n, d) in enumerate(files))})


def test_samples_are_incomplete_until_the_order_is_added():
    before = check_documents(_sample_case(sample_documents()))
    assert before.missing == ("purchase_order",) and before.problems == () and not before.ready

    case = _sample_case([*sample_documents(), sample_purchase_order()])
    after = check_documents(case)
    assert after.ready and after.warnings == ()
    assert after.present == ("invoice", "purchase_order", "delivery_proof", "messages")
    assert suggest_facts(case).delivery_date == date(2026, 5, 14)


def test_samples_are_marked_and_fully_read():
    docs = {read_document(n, d).kind: read_document(n, d) for n, d in [*sample_documents(), sample_purchase_order()]}
    assert all("SAMPLE" in d.text and d.warnings == () for d in docs.values())
    assert docs["invoice"].fields == {
        "invoice_no": "PD/2026-27/014", "po_no": "AB/PO/2026/118", "po_date": "2026-05-02",
        "client": "Apex Builders", "amount": 185000.0, "issue_date": "2026-05-14", "terms_days": 30,
    }


def test_samples_agree_with_the_demo_ledger(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "ledgeai.db")
    monkeypatch.setattr(db, "_engine", None)
    db.reset_to_golden()
    with db.get_session() as s:
        apex = next(i.id for i in open_invoices(s) if i.client == "Apex Builders")
        for name, data in [*sample_documents(), sample_purchase_order()]:
            assert add_document(s, apex, name, data, read_document(name, data))
            assert not add_document(s, apex, name, data, read_document(name, data))
        result = check_documents(load_case(s, apex))
    db._engine.dispose()
    assert result.ready and result.problems == ()


def test_samples_are_identical_in_another_process():
    code = ("import hashlib; from data.sample_case import *; "
            "print([hashlib.sha256(d).hexdigest() for _, d in [*sample_documents(), sample_purchase_order()]])")
    runs = {subprocess.run([sys.executable, "-c", f"import time; time.sleep({s}); {code}"],
                           capture_output=True, text=True, check=True).stdout for s in (0, 1.1)}
    assert len(runs) == 1


# ── Scans and photos ──────────────────────────────────────────────────

def _scan(text: str, kind: str) -> bytes:
    """The page as a picture, slightly crooked like a real scan, with no text inside the file."""
    import io
    import pypdfium2
    page = pypdfium2.PdfDocument(pdf(text))[0].render(scale=2).to_pil().rotate(0.7, fillcolor="white")
    out = io.BytesIO()
    page.convert("RGB").save(out, kind)
    return out.getvalue()


@pytest.mark.parametrize("name,kind", [("scan.pdf", "PDF"), ("photo.jpg", "JPEG")])
def test_scan_is_read_and_flagged_for_checking(name, kind):
    doc = read_document(name, _scan(INVOICE, kind))
    assert doc.kind == "invoice"
    assert (doc.fields["amount"], doc.fields["issue_date"]) == (185_000, "2026-05-14")
    assert "Check every value" in doc.warnings[0]


def test_scan_reader_never_needs_the_internet(monkeypatch):
    import socket
    from data import ocr
    ocr._engine.cache_clear()
    monkeypatch.setattr(socket.socket, "connect", lambda *a: pytest.fail("tried to connect"))
    assert "INVOICE" in ocr.read_image(_scan(INVOICE, "PNG"))[0]


# Faults found by running 626 real scanned receipts (SROIE) through the reader
@pytest.mark.parametrize("line,amount", [
    ("Total 2", None), ("Total In of GST 600", None), ("Total Included GST @ 6% 1.42", None),
    ("Total Rs 33.92\nTotal Rounded Rs 33.90", 33.9), ("Net Total 343.95", 343.95), ("Total 185000", 185_000),
])
def test_totals_on_real_bills(line, amount):
    assert read_invoice("a.txt", f"TAX INVOICE\n{line}\n".encode()).fields.get("amount") == amount


@pytest.mark.parametrize("line,when", [
    ("29-12-2017 20:17", "2017-12-29"), ("Date 29/12/201711:41", "2017-12-29"),
    ("Due 29/12/2017", None), ("29/12/2017\n30/12/2017", None),
])
def test_invoice_date_without_a_label(line, when):
    assert read_invoice("a.txt", f"TAX INVOICE\n{line}\n".encode()).fields.get("issue_date") == when


# Wording taken from 33 real Indian GST invoices
@pytest.mark.parametrize("lines,amount", [
    ("G.Amt 707.10 SGST Amt. 41.58 IGST Amt. 0.00 Cr.Note Net. Amt.. 776.00", 776),
    ("Rupees: Six Hundred Fifty Eight Only   To Pay   ..   658.00", 658),
    ("Amt.:1082.00 /DBT", 1082),
    ("Net Amount 5978.07\nRupees Five Thousand Nine Hundred Seventy Eight Only", 5978),
    ("Rs. One Lakh Eighty Five Thousand Only", 185_000),
    ("Rs. One Lakh Eihty Five Thousand Only", None),                  # misread word: no guess
    ("Rupees Ninety Only\nGrand Total 658.00", None),                 # figures and words disagree
])
def test_amounts_on_real_gst_invoices(lines, amount):
    assert read_invoice("a.txt", f"TAX INVOICE\n{lines}\n".encode()).fields.get("amount") == amount


def test_title_buyer_and_number_on_one_line():
    doc = read("Asha Pharma   TAX INVOICE   Inv. No.:56408/Credit\nPlot 9, Surat   M/s. 1032=Apex Medical   Date:25/11/2022\n")
    assert (doc.kind, doc.fields["invoice_no"], doc.fields["client"], doc.fields["issue_date"]) == \
        ("invoice", "56408", "Apex Medical", "2022-11-25")


# ── Customers already in the ledger ───────────────────────────────────

KNOWN = ["Lakshmi Medical Stores", "Metro Interiors", "Apex Builders", "Apex Builders North", "Raj"]


@pytest.mark.parametrize("page,name", [
    ("ASHA PHARMA   LAKSHMI MEDICAL STORES,(VA\n", "Lakshmi Medical Stores"),
    ("LAKSHM1MEDICALSTORE[V.R]   PAN No.", "Lakshmi Medical Stores"),      # misread, and no spaces
    ("M/s Lakshmi Medical", "Lakshmi Medical Stores"),
    ("To Apex Builders North, Pune", "Apex Builders North"),
    ("To Apex Builders, Pune", "Apex Builders"),
    ("Metro Interiors   Apex Builders", None),                              # two customers: do not choose
    ("Raj Kumar Traders", None),                                            # too short to be sure
    ("Lakshmi Hardware", None),
    ("", None),
])
def test_known_customer_is_found_without_a_label(page, name):
    from data.documents import match_client
    assert match_client(page, KNOWN) == name


# The tax table of a common Indian billing program, with made-up amounts
TABLE = "Tax Type   Amount   CGST   SGST   IGST Net Amt.   Amount Discount   CNNo. Others\n"


@pytest.mark.parametrize("rows,amount", [
    ("GST 12%   1000.00   60.00   60.00   0.00   1120.00   1010.00 10.00   60.00+60.00   0.00 1120.00", 1120),
    ("GST 12.00%   1103.58   66.21   66.21   0.00   1236.00\n"
     "GST 18.00%   2092.89   188.36   188.36   0.00   2469.61   3261.70   0.00 3706.00", 3706),
    ("GST 12%   1000.00   60.00   60.00   0.00   1120.00   0.00 1130.00", None),       # does not match the sum
    ("GST 12%   1000.00   66.00   60.00   0.00   1120.00   0.00 1120.00", None),       # a misread tax amount
])
def test_total_from_a_tax_table_that_adds_up(rows, amount):
    assert read_invoice("a.txt", f"TAX INVOICE\n{TABLE}{rows}\n".encode()).fields.get("amount") == amount


def test_a_phone_number_is_never_a_total():
    assert "amount" not in read_invoice("a.txt", b"TAX INVOICE\nNet Amount PHONE 9800000001,9811111112\n").fields
