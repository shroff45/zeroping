# data/sample_case.py
# Made-up papers for the demo's late invoice (Priya Designs and Apex Builders).
# Every file is marked SAMPLE and has no real GSTIN, phone number or signature.

from __future__ import annotations

from datetime import datetime, timezone

from fpdf import FPDF

_MARK = "SAMPLE - fictional document for the LedgeAI demo"
# A fixed creation time gives the same bytes every run, so adding a sample twice is spotted.
_CREATED = datetime(2026, 5, 14, tzinfo=timezone.utc)

_ITEMS = [
    ("Reception desk", "1", "65,000.00", "65,000.00"),
    ("Modular workstation", "4", "17,500.00", "70,000.00"),
    ("Wall panelling, supply and fitting", "1", "21,780.00", "21,780.00"),
]
_TOTALS = [
    ("Taxable value", "1,56,780.00"), ("CGST 9%", "14,110.20"), ("SGST 9%", "14,110.20"),
    ("Round off", "-0.40"), ("Grand Total", "Rs. 1,85,000.00"),
]


def _pdf(seller: str, title: str, details: list[str], items: list[tuple], totals: list[tuple],
         footer: list[str]) -> bytes:
    pdf = FPDF()
    pdf.set_creation_date(_CREATED)
    pdf.set_title(f"SAMPLE {title}")
    pdf.add_page()

    def line(text: str, size: int = 10, style: str = "", align: str = "L", height: float = 6) -> None:
        pdf.set_font("Helvetica", style, size)
        pdf.cell(0, height, text, align=align, new_x="LMARGIN", new_y="NEXT")

    pdf.set_text_color(180, 0, 0)
    line(_MARK, 9, "B", "C")
    pdf.set_text_color(0, 0, 0)
    line(seller, 15, "B", height=9)
    line("Bengaluru, Karnataka   GSTIN: not shown on this sample", 9)
    pdf.ln(3)
    line(title, 13, "B", "C", 9)
    for text in details:
        line(text)
    pdf.ln(3)

    widths = (90, 20, 35, 40) if len(items[0]) == 4 else (140, 45)
    for i, row in enumerate(items):
        pdf.set_font("Helvetica", "B" if i == 0 else "", 10)
        for j, (width, text) in enumerate(zip(widths, row)):
            pdf.cell(width, 7, text, border=1, align="L" if j == 0 else "R")
        pdf.ln()
    for label, value in totals:
        pdf.set_font("Helvetica", "B" if label == "Grand Total" else "", 10)
        pdf.cell(145, 7, label, align="R")
        pdf.cell(40, 7, value, border=1, align="R", new_x="LMARGIN", new_y="NEXT")
    pdf.ln(4)
    for text in footer:
        line(text)
    return bytes(pdf.output())


def _invoice() -> bytes:
    return _pdf(
        "Priya Designs", "TAX INVOICE",
        ["Invoice No: PD/2026-27/014", "Invoice Date: 14/05/2026", "PO No: AB/PO/2026/118", "PO Date: 02/05/2026",
         "Bill To: Apex Builders", "Bengaluru, Karnataka"],
        [("Item", "Qty", "Rate (Rs.)", "Value (Rs.)"), *_ITEMS], _TOTALS,
        ["Payment terms: 30 days from the invoice date", "For Priya Designs (sample, not signed)"],
    )


def _challan() -> bytes:
    return _pdf(
        "Priya Designs", "DELIVERY CHALLAN",
        ["Challan No: PD/DC/031", "Challan Date: 14/05/2026", "Invoice No: PD/2026-27/014",
         "PO No: AB/PO/2026/118", "Deliver To: Apex Builders", "Bengaluru, Karnataka"],
        [("Item", "Qty"), *((name, qty) for name, qty, _, _ in _ITEMS)], [],
        ["All items received in good condition and fitted.", "Received on: 14/05/2026",
         "For Apex Builders: Site Manager (sample, not a real signature)"],
    )


_CHAT = f"""\
14/05/26, 5:40 pm - Priya Designs: [{_MARK}]
14/05/26, 5:42 pm - Priya Designs: Hello, the desk, workstations and panelling are fitted at your office today. Invoice PD/2026-27/014 for Rs. 1,85,000 is attached.
14/05/26, 6:05 pm - Apex Builders: Received, thank you. The work looks good.
15/06/26, 11:10 am - Priya Designs: Hello, the invoice was due on 13 June. Could you tell me when it will be paid?
15/06/26, 1:25 pm - Apex Builders: Accounts is checking. We will pay by the end of the month.
02/07/26, 10:15 am - Priya Designs: Good morning, the payment has not come yet. Please check.
02/07/26, 4:48 pm - Apex Builders: Our own client has not paid us. Please give us some more time.
"""


def sample_documents() -> list[tuple[str, bytes]]:
    """Invoice, delivery challan and WhatsApp chat. The purchase order is left out on purpose."""
    return [
        ("SAMPLE-invoice-PD-014.pdf", _invoice()),
        ("SAMPLE-delivery-challan-031.pdf", _challan()),
        ("SAMPLE-WhatsApp-chat-Apex-Builders.txt", _CHAT.encode("utf-8")),
    ]


def sample_purchase_order() -> tuple[str, bytes]:
    """The missing order, added later in the demo."""
    return "SAMPLE-purchase-order-118.pdf", _pdf(
        "Apex Builders", "PURCHASE ORDER",
        ["PO No: AB/PO/2026/118", "PO Date: 02/05/2026", "Vendor: Priya Designs", "Bill To: Apex Builders",
         "Expected delivery: 14/05/2026"],
        [("Item", "Qty", "Rate (Rs.)", "Value (Rs.)"), *_ITEMS], _TOTALS,
        ["Payment terms: 30 days from the invoice date", "For Apex Builders (sample, not signed)"],
    )
