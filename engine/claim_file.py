# engine/claim_file.py
# Builds the claim file the owner takes to a CA or lawyer: a ZIP with a PDF
# summary, the original documents, the reminders sent and a list of checksums.
# Pure function: the same case always gives the same bytes.

from __future__ import annotations

import hashlib
import io
import re
import unicodedata
import zipfile
from datetime import date, datetime, time, timezone

from fpdf import FPDF
from fpdf.enums import TableBordersLayout, XPos, YPos
from fpdf.fonts import FontFace

from core.money import format_inr, to_decimal
from core.recovery import (
    CaseDocument, CaseEvent, DocumentCheck, Eligibility, InterestResult, RecoveryCase,
)

SUMMARY, REMINDERS, FILE_LIST = "00_Claim_Summary.pdf", "90_Reminders_Sent.txt", "99_File_List.txt"

# Also the order in which documents appear in the ZIP.
_KIND = {
    "invoice": "Invoice", "purchase_order": "Purchase order", "delivery_proof": "Delivery proof",
    "messages": "Messages", "other": "Other document",
}
_LANGUAGE = {"en": "English", "hi": "Hindi"}


def build_claim_file(
    case: RecoveryCase,
    check: DocumentCheck,
    eligibility: Eligibility,
    interest: InterestResult | None,
    files: dict[int, bytes],
) -> bytes:
    """
    ZIP for a CA or lawyer. Raises ValueError, in plain words, if the case is not
    ready or a file is missing or changed.

    Event details read here: stage, language, channel, subject, body, whatsapp for
    reminders, and text for replies. Any of them may be absent.
    """
    _refuse_if_not_ready(case, check, eligibility, interest)
    documents = _named_documents(case, files)
    entries = [(SUMMARY, _summary_pdf(case, check, eligibility, interest, documents))]
    entries += [(name, files[doc.id]) for name, doc in documents]
    entries.append((REMINDERS, _reminders_text(case).encode("utf-8")))
    entries.append((FILE_LIST, _file_list(case, documents, entries).encode("utf-8")))

    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        for name, data in entries:
            info = zipfile.ZipInfo(name, date_time=(*case.as_of.timetuple()[:3], 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.create_system = 3                  # same bytes on Windows and Linux
            info.external_attr = 0o644 << 16
            z.writestr(info, data)
    return out.getvalue()


# ── Checks ────────────────────────────────────────────────────────────

def _refuse_if_not_ready(case, check, eligibility, interest) -> None:
    if eligibility.status == "appears_ineligible":
        raise ValueError(_with_list("This invoice does not appear to qualify, so no claim file was made.",
                                    eligibility.reasons))
    if eligibility.status == "needs_information":
        raise ValueError(_with_list("Please answer these questions before making the claim file:",
                                    eligibility.questions or eligibility.reasons))
    if not check.ready:
        gaps = [f"Missing: {_KIND[k].lower()}" for k in check.missing] + list(check.problems)
        raise ValueError(_with_list("The documents are not ready for a claim file.", gaps))
    if interest and to_decimal(interest.principal) != to_decimal(case.invoice.amount):
        raise ValueError("The interest was worked out on a different amount from the invoice. "
                         "Please calculate it again.")


def _with_list(message: str, items) -> str:
    return "\n".join([message, *(f"- {i}" for i in items)])


def _named_documents(case: RecoveryCase, files: dict[int, bytes]) -> list[tuple[str, CaseDocument]]:
    """Documents in reading order with their names in the ZIP. Checks each file is unchanged."""
    order = list(_KIND)
    named = []
    for n, doc in enumerate(sorted(case.documents, key=lambda d: (order.index(d.kind), d.id)), 1):
        if doc.id not in files:
            raise ValueError(f"The file {_printable(doc.filename)} is missing. Please add it again.")
        if hashlib.sha256(files[doc.id]).hexdigest() != doc.sha256.lower():
            raise ValueError(f"The file {_printable(doc.filename)} has changed since it was added. "
                             "Please add it again.")
        # The running number makes every name different.
        kind = _KIND[doc.kind].title().replace(" ", "_")
        named.append((f"{n:02d}_{kind}_{_safe_filename(doc.filename)}", doc))
    return named


# ── Text helpers ──────────────────────────────────────────────────────

def _safe_filename(name: str) -> str:
    """Plain ASCII letters, digits, dot, dash and underscore only, with no folders."""
    base = re.split(r"[/\\]", name)[-1]
    base = unicodedata.normalize("NFKD", base).encode("ascii", "ignore").decode()
    stem, dot, ext = base.rpartition(".")
    if not dot:
        stem, ext = base, ""
    stem = re.sub(r"[^A-Za-z0-9-]+", "_", stem).strip("_-")[:60].strip("_-") or "document"
    ext = re.sub(r"[^A-Za-z0-9]", "", ext)[:8].lower()
    return f"{stem}.{ext}" if ext else stem


def _printable(text: str) -> str:
    """One line without control characters, so a name cannot forge extra lines in our lists."""
    joiners = "\u200c\u200d"                         # Hindi spelling needs these two
    return " ".join("".join(
        c if c in joiners or unicodedata.category(c)[0] not in "CZ" else " " for c in str(text)
    ).split())


_PLAIN = str.maketrans({
    "\u2018": "'", "\u2019": "'", "\u201c": '"', "\u201d": '"', "\u2010": "-", "\u2011": "-",
    "\u2012": "-", "\u2013": "-", "\u2014": "-", "\u2212": "-", "\u2022": "-", "\u2026": "...",
    "\u2264": "<=", "\u2265": ">=", "\u2192": "->",
})


def _latin(text: str, limit: int = 1500) -> str:
    """Text the PDF fonts can show. Other scripts become a visible placeholder."""
    text = re.sub(r"\u20b9\s*", "Rs. ", unicodedata.normalize("NFC", _printable(text)))
    out = []
    for c in text.translate(_PLAIN):
        if ord(c) > 255:                            # keep the letter if only the accent is unusual
            base = unicodedata.normalize("NFKD", c)[0]
            c = base if base.isascii() else "\0"
        out.append(c)
    text = re.sub(r"\0(?:[\0 ]*\0)?", "[text not in English script]", "".join(out))
    return text if len(text) <= limit else text[:limit - 3].rstrip() + "..."


def _latin_name(name: str) -> str:
    """A name for the PDF, pointing to the exact spelling when it cannot be shown in full."""
    shown = _latin(name, 200)
    return shown if shown == _printable(name) else f"{shown} (exact name in {FILE_LIST})"


def _day(d: date) -> str:
    return f"{d.day:02d} {d:%b %Y}"


def _money(amount: float) -> str:
    text = format_inr(amount, symbol="Rs. ", paise=True)
    return text if re.search(r"\.\d\d$", text) else text + ".00"      # so columns line up


# ── Reminders ─────────────────────────────────────────────────────────

def _sorted_events(case: RecoveryCase, kind: str) -> list[CaseEvent]:
    # Wall-clock order: some times may carry a zone and others not, which cannot be compared.
    return sorted((e for e in case.events if e.kind == kind), key=lambda e: e.at.replace(tzinfo=None))


def _reminder_label(detail: dict) -> str:
    stage = _printable(detail.get("stage") or "").capitalize()
    language = detail.get("language")
    language = _LANGUAGE.get(language, _printable(language or "")) or "language not recorded"
    channel = _printable(detail.get("channel") or "")
    return f"{stage or 'Stage not recorded'}, {language}" + (f", by {channel}" if channel else "")


def _approved_wording(case: RecoveryCase, sent: CaseEvent) -> CaseEvent | None:
    """Last approval before this reminder that does not contradict its stage or language."""
    when = sent.at.replace(tzinfo=None)
    matches = [
        a for a in _sorted_events(case, "reminder_approved")
        if a.at.replace(tzinfo=None) <= when
        and all(not sent.detail.get(k) or a.detail.get(k) == sent.detail[k] for k in ("stage", "language"))
    ]
    return matches[-1] if matches else None


def _wording(detail: dict) -> list[str]:
    parts = []
    channel = str(detail.get("channel") or "").lower()
    if channel != "whatsapp" and detail.get("body"):
        if detail.get("subject"):
            parts.append(f"Subject: {detail['subject']}")
        parts.append(str(detail["body"]))
    if channel != "email" and detail.get("whatsapp"):
        parts += ["WhatsApp text:", str(detail["whatsapp"])]
    # Fall back to whatever was saved rather than hide it.
    return parts or [str(detail[k]) for k in ("subject", "body", "whatsapp", "text") if detail.get(k)]


def _reminders_text(case: RecoveryCase) -> str:
    rule = "-" * 60
    out = ["REMINDERS SENT", f"Buyer: {_printable(case.invoice.client)}", f"As of: {_day(case.as_of)}", ""]
    sent = _sorted_events(case, "reminder_sent")
    if not sent:
        out += ["No reminder is recorded as sent.", ""]
    for n, event in enumerate(sent, 1):
        out += [rule, f"{n}. {_day(event.at.date())} - {_reminder_label(event.detail)}", rule]
        wording = _wording(event.detail)
        if not wording and (approved := _approved_wording(case, event)):
            wording = _wording({**approved.detail, **event.detail})
            if wording:
                out.append(f"(Wording as approved on {_day(approved.at.date())})")
        out += [*(wording or ["The wording was not saved."]), ""]
    replies = _sorted_events(case, "reply_received")
    if replies:
        out += ["REPLIES RECEIVED", ""]
    for n, event in enumerate(replies, 1):
        out += [rule, f"{n}. {_day(event.at.date())}", rule, _reply_text(event) or "The reply text was not saved.", ""]
    return "\n".join(out)


def _reply_text(event: CaseEvent) -> str:
    return next((str(event.detail[k]) for k in ("text", "body", "summary") if event.detail.get(k)), "")


def _file_list(case: RecoveryCase, documents, entries) -> str:
    originals = {name: doc.filename for name, doc in documents}
    out = [
        "FILE LIST", "",
        f"Supplier (exact name): {_printable(case.enterprise.name)}",
        f"Buyer (exact name): {_printable(case.invoice.client)}",
        f"As of: {_day(case.as_of)}", "",
        "The SHA-256 code shows whether a file has been changed since this list was made.",
        "This list does not include itself.", "",
    ]
    for name, data in entries:
        out += [name, f"  SHA-256: {hashlib.sha256(data).hexdigest()}"]
        if name in originals:
            out.append(f"  Original name: {_printable(originals[name])}")
    return "\n".join(out) + "\n"


# ── PDF ───────────────────────────────────────────────────────────────

_INK, _MUTED, _NAVY = (30, 30, 30), (105, 105, 105), (28, 52, 84)
_LINE, _SHADE = (200, 205, 212), (236, 240, 245)


class _Pdf(FPDF):
    def footer(self) -> None:
        self.set_y(-13)
        self.set_font("Helvetica", size=8)
        self.set_text_color(*_MUTED)
        self.cell(self.epw / 2, 5, "Draft for professional review. Not legal advice. Not filed.")
        self.cell(self.epw / 2, 5, f"Page {self.page_no()} of {{nb}}", align="R")

    def body_font(self, bold: bool = False, size: float = 9.5) -> None:
        self.set_font("Helvetica", "B" if bold else "", size)
        self.set_text_color(*_INK)

    def para(self, text: str, indent: float = 0) -> None:
        self.set_x(self.l_margin + indent)
        self.multi_cell(self.epw - indent, 4.8, text, align="L", new_x=XPos.LMARGIN, new_y=YPos.NEXT)

    def section(self, title: str, room: float = 22) -> None:
        """Heading that moves to the next page if fewer than `room` mm would follow it."""
        self.ln(3.5)
        if self.will_page_break(room):
            self.add_page()
        self.set_font("Helvetica", "B", 11)
        self.set_text_color(*_NAVY)
        self.cell(0, 6, title, new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        self.set_draw_color(*_LINE)
        self.line(self.l_margin, self.get_y(), self.w - self.r_margin, self.get_y())
        self.ln(1.5)
        self.body_font()

    def bullets(self, items) -> None:
        for item in items:
            if self.will_page_break(4.8):           # keep the dash with its text
                self.add_page()
            y = self.get_y()
            self.cell(4, 4.8, "-")
            self.set_y(y)
            self.para(_latin(item), indent=4)
            self.ln(0.8)

    def grid(self, rows, widths, align, heading: bool = True, bold_last: bool = False) -> None:
        self.body_font(size=9)
        self.set_draw_color(*_LINE)
        with self.table(
            col_widths=widths, text_align=align, line_height=4.6, padding=(0.8, 1.5), v_align="TOP",
            borders_layout=TableBordersLayout.HORIZONTAL_LINES if heading else TableBordersLayout.NONE,
            first_row_as_headings=heading,
            headings_style=FontFace(emphasis="BOLD", color=_NAVY, fill_color=_SHADE),
        ) as table:
            for i, row in enumerate(rows):
                bold = bold_last and i == len(rows) - 1
                table.row(row, style=FontFace(emphasis="BOLD", fill_color=_SHADE) if bold else None)
        self.body_font()

    def facts(self, pairs) -> None:
        """Label and value pairs, labels in bold."""
        self.set_draw_color(*_LINE)
        self.body_font()
        with self.table(col_widths=(42, 138), text_align="LEFT", line_height=4.8, padding=(0.4, 0), v_align="TOP",
                        borders_layout=TableBordersLayout.NONE, first_row_as_headings=False) as table:
            for label, value in pairs:
                row = table.row()
                row.cell(label, style=FontFace(color=_MUTED))
                row.cell(value)


def _summary_pdf(case, check, eligibility, interest, documents) -> bytes:
    pdf = _Pdf(format="A4")
    pdf.set_creation_date(datetime.combine(case.as_of, time(), timezone.utc))
    pdf.set_title("Draft claim summary for professional review")
    pdf.set_margins(15, 14, 15)
    pdf.set_auto_page_break(True, 18)
    pdf.add_page()

    pdf.set_font("Helvetica", "B", 16)
    pdf.set_text_color(*_NAVY)
    pdf.cell(0, 8, "Draft claim summary for professional review", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.set_font("Helvetica", size=9.5)
    pdf.set_text_color(*_MUTED)
    pdf.cell(0, 5, f"Late payment by a buyer. Position as of {_day(case.as_of)}.",
             new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.ln(3)

    pdf.set_draw_color(176, 122, 20)
    pdf.set_fill_color(255, 248, 230)
    pdf.body_font()
    pdf.multi_cell(0, 5, "**This is a draft. It is not legal advice and it has not been filed anywhere.**\n"
                         "A CA or lawyer must check every fact, date and amount before it is used.",
                   border=1, fill=True, align="L", markdown=True, padding=(2, 3),
                   new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.set_fill_color(255, 255, 255)               # tables would reuse the box colour

    _parties(pdf, case)
    _timeline(pdf, case, eligibility)
    _amounts(pdf, case, interest)

    pdf.section("Why it appears to qualify")
    pdf.bullets(eligibility.reasons or ("No reasons were recorded.",))
    if eligibility.rules_version:
        pdf.set_text_color(*_MUTED)
        pdf.para(f"Rules used: {_latin(eligibility.rules_version)}")
        pdf.set_text_color(*_INK)

    confirm = [*eligibility.caveats, *(interest.caveats if interest else ()),
               *check.warnings, *eligibility.questions]
    pdf.section("What a CA or lawyer must confirm")
    pdf.bullets(dict.fromkeys(confirm) or ("Every fact, date and amount in this summary.",))

    pdf.section("Documents attached")
    if documents:
        pdf.grid([("No.", "Type", "File name in this ZIP"),
                  *((name[:name.index("_")], _KIND[doc.kind], name) for name, doc in documents)],
                 (12, 36, 132), ("LEFT", "LEFT", "LEFT"))
    else:
        pdf.para("No documents are attached.")
    pdf.ln(1.5)
    pdf.para(f"Full reminder wording is in {REMINDERS}. Original names and checksums are in {FILE_LIST}.")

    pdf.section("Professional review", room=42)
    for label in ("Reviewed by", "Date", "Signature"):
        pdf.ln(5)
        pdf.cell(28, 6, label)
        pdf.set_draw_color(*_MUTED)
        pdf.line(pdf.get_x(), pdf.get_y() + 5.5, pdf.get_x() + 85, pdf.get_y() + 5.5)
        pdf.ln(6)
    return bytes(pdf.output())


def _field(case: RecoveryCase, kind: str, key: str) -> str:
    """First value read from a document of this kind, or a plain 'not found'."""
    values = (d.fields.get(key) for d in case.documents if d.kind == kind)
    return next((_latin(v, 100) for v in values if v), "Not found in the documents")


def _parties(pdf: _Pdf, case: RecoveryCase) -> None:
    e, inv, facts = case.enterprise, case.invoice, case.facts
    unknown = "Not given"
    yes_no = {True: "Yes", False: "No", None: unknown}
    udyam = _latin(e.udyam_number, 100) if e.udyam_number else unknown
    if e.udyam_date:
        udyam += f" (registered {_day(e.udyam_date)})"
    pdf.section("Supplier")
    pdf.facts([
        ("Name", _latin_name(e.name)),
        ("Udyam number", udyam),
        ("Size", (e.size or unknown).capitalize()),
        ("Activity", (e.activity or unknown).capitalize()),
    ])
    pdf.section("Buyer")
    pdf.facts([("Name", _latin_name(inv.client))])
    pdf.section("Invoice")
    pdf.facts([
        ("Invoice number", _field(case, "invoice", "invoice_no")),
        ("Purchase order", _field(case, "purchase_order", "po_no")),
        ("Invoice date", _day(inv.issue_date)),
        ("Amount", _money(inv.amount)),
        ("Payment terms", f"{inv.terms_days} days"),
        ("Terms in writing", yes_no[facts.written_terms]),
        ("Buyer objected in writing", yes_no[facts.disputed]),
    ])


def _timeline(pdf: _Pdf, case: RecoveryCase, eligibility: Eligibility) -> None:
    rows = [(case.invoice.issue_date, "Invoice issued")]
    if case.facts.delivery_date:
        rows.append((case.facts.delivery_date, "Goods accepted or service completed"))
    if eligibility.pay_by:
        rows.append((eligibility.pay_by, "Last day to pay under the rules"))
    for e in _sorted_events(case, "reminder_sent"):
        rows.append((e.at.date(), f"Reminder sent: {_latin(_reminder_label(e.detail), 120)}"))
    for e in _sorted_events(case, "reply_received"):
        text = _latin(_reply_text(e), 160)
        rows.append((e.at.date(), f"Reply received: {text}" if text else "Reply received"))
    rows.sort(key=lambda r: r[0])                   # stable, so same-day rows keep this order

    pdf.section("Timeline")
    pdf.grid([("Date", "What happened"), *((_day(d), what) for d, what in rows)],
             (30, 150), ("LEFT", "LEFT"))
    missing = [what for value, what in ((case.facts.delivery_date, "The delivery date"),
                                        (eligibility.pay_by, "The last day to pay")) if not value]
    for what in missing:
        pdf.ln(1)
        pdf.para(f"{what} is not recorded.")


def _amounts(pdf: _Pdf, case: RecoveryCase, interest: InterestResult | None) -> None:
    pdf.section("Amount")
    if interest is None:
        pdf.grid([("Item", "Amount"), ("Principal (invoice amount)", _money(case.invoice.amount))],
                 (130, 50), ("LEFT", "RIGHT"))
        pdf.ln(1.5)
        pdf.para("Interest was not calculated.")
        return
    period = f"{_day(interest.from_date)} to {_day(interest.to_date)}"
    pdf.grid([
        ("Item", "Amount"),
        ("Principal (invoice amount)", _money(interest.principal)),
        (f"Interest, {period}", _money(interest.interest)),
        ("Total", _money(interest.total)),
    ], (130, 50), ("LEFT", "RIGHT"), bold_last=True)
    if interest.lines:
        pdf.ln(3)
        if pdf.will_page_break(18):
            pdf.add_page()
        pdf.body_font(bold=True)
        pdf.para("How the interest was worked out")
        pdf.ln(1)
        pdf.grid([
            ("From", "To", "Opening amount", "Rate a year", "Interest"),
            *((_day(l.start), _day(l.end), _money(l.opening), f"{l.annual_rate_pct:.4g}%", _money(l.interest))
              for l in interest.lines),
        ], (32, 32, 44, 28, 44), ("LEFT", "LEFT", "RIGHT", "RIGHT", "RIGHT"))
