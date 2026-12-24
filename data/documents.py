# data/documents.py
# Reads the papers behind a late invoice: PDFs, scans, photos, WhatsApp exports,
# saved emails and plain text. These facts end up in legal papers, so a value
# is used only when it stands next to its own label. Anything unclear is left
# out with a warning, never guessed.

from __future__ import annotations

import calendar
import re
from collections.abc import Iterable
from datetime import date
from difflib import SequenceMatcher
from email import message_from_bytes, policy
from pathlib import PurePath

from core.money import format_inr
from core.recovery import ParsedDocument
from data.invoice_parser import _extract_text, _parse_amount, _parse_date
from engine.document_check import show_date, unread_fields

IMAGE_TYPES = (".jpg", ".jpeg", ".png", ".webp")
MAX_BYTES = 10 * 1024 * 1024
_MAX_LINES, _MAX_LINE = 5000, 300        # keeps odd files from slowing the search down

_SET_TYPE = "Please set the document type yourself."


def read_document(filename: str, data: bytes) -> ParsedDocument:
    """Read one file. Never raises: a file that cannot be read comes back as "other" with a warning."""
    if len(data) > MAX_BYTES:
        return _unreadable(f"This file is larger than {MAX_BYTES // (1024 * 1024)} MB, so it was not read.")
    if not data:
        return _unreadable("This file is empty.")
    try:
        ext = PurePath(filename).suffix.lower()
        if b"%PDF-" in data[:1024] or ext == ".pdf":
            text = _clean(_extract_text(data))
            return _read_text(text) if text.strip() else _read_scan(data, pdf=True)
        if ext in IMAGE_TYPES or data.startswith((b"\xff\xd8\xff", b"\x89PNG")):
            return _read_scan(data, pdf=False)
        if ext == ".eml":
            return _read_email(data)
        text = _decode(data) if ext in (".txt", ".csv", "") else None
    except Exception:       # damaged and locked files fail in many different ways
        return _unreadable("This file is damaged or locked, so its text could not be read.")
    if text is None:
        return _unreadable("The text in this file could not be read. PDF, photo and .txt files work best.")
    return _read_text(text)


# ── Getting the text ──────────────────────────────────────────────────

def _unreadable(why: str) -> ParsedDocument:
    return ParsedDocument(kind="other", text="", warnings=(f"{why} {_SET_TYPE}",))


def _read_scan(data: bytes, pdf: bool) -> ParsedDocument:
    try:
        from data import ocr
        if pdf:
            text, unsure, pages = ocr.read_scanned_pdf(data)
        else:
            (text, unsure), pages = ocr.read_image(data), 1
    except ImportError:
        return _unreadable("Scans cannot be read because the text reader is not installed.")
    if not text.strip():
        return _unreadable("No text could be found in this scan or photo.")
    notes = ["This was read from a scan or photo, so letters and numbers may be wrong. Check every value."]
    if unsure:
        notes.append(f"{unsure} part{'s were' if unsure > 1 else ' was'} hard to read.")
    if pages > ocr.MAX_PAGES:
        notes.append(f"Only the first {ocr.MAX_PAGES} of {pages} pages were read.")
    parsed = _read_text(_clean(text))
    return parsed.model_copy(update={"warnings": (*notes, *parsed.warnings)})


def _decode(data: bytes) -> str | None:
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        text = data.decode("utf-16", errors="replace")
    else:
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = data.decode("cp1252", errors="replace")
    return None if "\x00" in text or not text.strip() else _clean(text)


def _clean(text: str) -> str:
    text = text.encode("utf-8", errors="ignore").decode("utf-8").replace("\x00", "")
    text = re.sub(r"[\u200e\u200f\u202a-\u202e\ufeff]", "", text)      # hidden marks in iPhone exports
    return re.sub(r"[\u202f\u00a0]", " ", text).replace("\r\n", "\n").replace("\r", "\n")


def _read_email(data: bytes) -> ParsedDocument:
    msg = message_from_bytes(data, policy=policy.default)
    if not msg["From"] and not msg["Subject"]:
        return _unreadable("This does not look like a saved email.")
    body = msg.get_body(preferencelist=("plain", "html"))
    content = body.get_content() if body else ""
    if body and body.get_content_type() == "text/html":
        content = re.sub(r"<[^>]+>", " ", content)
    head = "\n".join(f"{h}: {msg[h]}" for h in ("From", "To", "Date", "Subject") if msg[h])
    warnings = ("Files attached to this email were not read. Add them separately.",) \
        if any(msg.iter_attachments()) else ()
    return ParsedDocument(kind="messages", text=_clean(f"{head}\n\n{content}"), warnings=warnings)


# ── Type of document ──────────────────────────────────────────────────

# Android: "14/05/26, 10:32 am - Ravi: hi"    iPhone: "[14/05/26, 10:32:11 AM] Ravi: hi"
_CHAT_LINE = re.compile(
    r"^\[?\d{1,2}[/.\-]\d{1,2}[/.\-]\d{2,4},? \d{1,2}[:.]\d{2}(?:[:.]\d{2})?(?: ?[ap]\.?m\.?)?(?:\] | - )\S", re.I)

_TITLES = {
    "other": r"pro\s*-?\s*forma\s+invoice|performa\s+invoice|quotation|estimate|credit\s+note|debit\s+note"
             r"|payment\s+receipt|receipt\s+voucher|statement\s+of\s+account",
    "delivery_proof": r"delivery\s+(?:chall?an|note|receipt)|proof\s+of\s+delivery|chall?an"
                      r"|goods\s+(?:receipt|received)(?:\s+note)?|material\s+receipt\s+note|grn|e\s*-?\s*way\s*bill"
                      r"|(?:work\s+|job\s+|service\s+)?completion\s+certificate|certificate\s+of\s+completion",
    "purchase_order": r"(?:purchase|work|service)\s+order",
    "invoice": r"(?:(?:tax|gst|retail|commercial|sales)\s+)?invoice|bill\s+of\s+supply",
}
# Words printed around a title that do not change what it is.
_FILLER = re.compile(r"\([^)]*\)|\b(?:original|duplicate|triplicate|copy|for|recipient|transporter|sample|document"
                     r"|page \d+(?: of \d+)?)\b", re.I)
_REFERENCE = re.compile(r"\b(?:against|per|your|our|the|this|see|ref|of|to|with|under|in|a|an|no)\b", re.I)
_CELLS = re.compile(r"\s{3,}|\|")
_COMBINED = re.compile(r"invoice\s*(?:cum|and|&|/|-)\s*(?:delivery\s+)?challan|challan\s*(?:cum|and|&|/|-)\s*"
                       r"(?:tax\s+)?invoice", re.I)

# Used only when there is no title. A number of another document counts less
# than wording that only one type of document has.
_CLUES = {
    "invoice": ((r"\b(?:tax|gst)\s+invoice\b", 3), (r"\b(?:invoice|bill)\s*(?:no|number|#)", 2), (r"\bbill(?:ed)?\s+to\b", 1),
                (r"\bifsc\b|bank\s+details", 1), (r"\b(?:amount|balance)\s+due\b", 1)),
    "purchase_order": ((r"\b(?:p\.?\s?o\.?|purchase\s+order)\s*(?:no|number|#)", 2), (r"^\s*(?:vendor|supplier)\b", 1),
                       (r"please\s+supply|pleased\s+to\s+(?:place|order)", 3)),
    "delivery_proof": ((r"\b(?:challan|grn)\s*(?:no|number|#)", 2), (r"\bvehicle\s*(?:no|number)", 1),
                       (r"received\s+(?:the\s+)?(?:above\s+)?(?:goods|material)|received\s+in\s+good"
                        r"|(?:work|job)\s+(?:has\s+been\s+|was\s+)?completed", 3)),
}


def _title(line: str) -> str | None:
    bare = _FILLER.sub(" ", line).strip(" -–|:*#=_.\t")
    for kind, pattern in _TITLES.items():
        if re.fullmatch(pattern, bare, re.I):
            return kind
        # "Priya Designs DELIVERY CHALLAN", but not "against your purchase order"
        end = re.search(rf"\s(?:{pattern})$", bare, re.I)
        if end and len(bare) <= 60 and " " in end[0].strip() and not _REFERENCE.search(bare[:end.start()]):
            return kind
    return None


def _classify(lines: list[str]) -> tuple[str, list[str]]:
    top = [x for x in lines if x.strip()][:40]
    for line in top:
        if len(line) <= 80 and _COMBINED.search(line):
            return "invoice", ["This is an invoice and a delivery challan in one. Add a signed copy or other "
                               "delivery proof separately."]
        # Printed bills put the seller, the title and the number side by side on one line.
        kind = _title(line) or next(filter(None, map(_title, _CELLS.split(line))), None)
        if kind == "other":
            return kind, [f"This looks like a {line.strip().lower()[:60]}, which does not count as an invoice, "
                          f"order or delivery proof. {_SET_TYPE}"]
        if kind:
            eway = re.search(r"way\s*bill", line, re.I)
            return kind, ["An e-way bill shows goods were sent, not that they were received. "
                          "Add a signed challan if you have one."] if eway else []
    scores = {k: sum(w for p, w in clues if any(re.search(p, x, re.I) for x in lines)) for k, clues in _CLUES.items()}
    for kind in scores:
        # "PURCHASE ORDER No. 7" near the top is a title with its number on the same line.
        if any(re.match(rf"\s*(?:{_TITLES[kind]})\b", x, re.I) and not re.match(r"\s*invoice", x, re.I)
               for x in top[:3]):
            scores[kind] += 2
    first, second = sorted(scores, key=scores.get, reverse=True)[:2]
    if scores[first] >= 3 and scores[first] - scores[second] >= 2:
        return first, ["This file has no clear title, so please check that the document type is right."]
    return "other", [f"Could not tell what this document is. {_SET_TYPE}"]


# ── Fields ────────────────────────────────────────────────────────────

_DATE = (r"(?:\d{4}-\d{1,2}-\d{1,2}|\d{1,2}[./-]\d{1,2}[./-](?:\d{4}|\d{2})"
         r"|\d{1,2}(?:st|nd|rd|th)?[ -]*[A-Za-z]{3,9}\.?,?[ -]*(?:\d{4}|\d{2})|[A-Za-z]{3,9} \d{1,2},? \d{4})(?!\d(?!\d?:\d\d))")      # scans can glue the time on: 29/12/201711:41
_NUMBER = r"[A-Za-z0-9][A-Za-z0-9/\-_.]*"
_NO = r"\s*(?:no\b|number\b|num\b|#|ref\b)\.?"
_INVOICE_NO = rf"(?:\b(?:invoice|inv)\.?{_NO}|(?<!way )(?<!way-)\bbill{_NO}|\binvoice(?=\s*:))"
_PO_NO = (rf"(?:\b(?:p\.?\s?o\.?|purchase\s+order|work\s+order|service\s+order|buyer'?s?'?\s+order|your\s+order)"
          rf"(?:{_NO}|(?=\s*:)))")
_RECEIVED = (r"(?:\b(?:received|delivered|completed|accepted)\s+on|\bdate\s+(?:of\s+)?(?:delivery|receipt|received"
             r"|completion|acceptance)|\b(?:delivery|receipt|received|completion|acceptance)\s+date)")
_NOT_YET = re.compile(r"\b(?:expected|scheduled|promised|due|estimated|proposed|planned|target|to be|not"
                      r"|payment|amount|cheque|order|po)\b", re.I)
_BARE_LABEL = re.compile(r"\b(?:date|no|number|terms|dated)\s*[.:#]?\s*$", re.I)


def _to_date(raw: str) -> date | None:
    day = _any_date(raw)
    return day if day and 1990 <= day.year <= 2100 else None


def _any_date(raw: str) -> date | None:
    word = re.search(r"[A-Za-z]{3,}", re.sub(r"(?<=\d)(?:st|nd|rd|th)\b", "", raw))
    if word is None:
        return _parse_date(raw.replace(".", "/"))
    month = word[0].lower()
    if month != "sept" and not any(m and m.lower().startswith(month) for m in calendar.month_name):
        return None
    numbers = re.findall(r"\d+", raw)
    if len(numbers) != 2:
        return None
    day, year = numbers
    return _parse_date(f"{day} {month[:3]} {year if len(year) == 4 else '20' + year}")


def _after(lines: list[str], label: str, value: str, skip=None) -> list[str]:
    """
    Values written straight after a label, or alone on the next line. `skip(before, previous line)`
    rejects a match. Stacked labels are not read, since the values below may belong to any of them.
    """
    found = []
    pattern = re.compile(rf"{label}\.?\s*[:\-–]?\s*({value})", re.I)
    alone = re.compile(rf"\s*{label}\s*[:\-–]?\s*", re.I)
    for i, line in enumerate(lines):
        previous = lines[i - 1] if i else ""
        hits = [(m[1], line[:m.start()]) for m in pattern.finditer(line)]
        if not hits and i + 1 < len(lines) and alone.fullmatch(line) and not _BARE_LABEL.search(previous) \
                and re.fullmatch(value, lines[i + 1].strip(), re.I):
            hits = [(lines[i + 1].strip(), "")]
        found += [v for v, before in hits if not (skip and skip(before, previous))]
    return found


def _numbers(lines: list[str], label: str) -> list[str]:
    found = [re.sub(r"/(?:credit|cash|dbt|debit)$", "", v, flags=re.I).rstrip(".-/_")
             for v in _after(lines, label, _NUMBER)]
    return [v for v in found if re.search(r"\d", v) and _to_date(v) is None]


def _dates(lines: list[str], label: str, skip=None) -> list[str]:
    return [d.isoformat() for d in map(_to_date, _after(lines, label, _DATE, skip)) if d]


def _own_date(lines: list[str], names: str, number: str, others: str | None) -> list[str]:
    """The date of an invoice or order. A bare "Date:" counts only if no other document is named near it."""
    exact = _dates(lines, rf"\b(?:{names})\s*(?:date|dt\.?)") + _dates(lines, rf"{number}\s*[:\-–]?\s*{_NUMBER}\s*,?\s*(?:dated|date|dt\.?)")
    if exact or others is None:
        return exact
    other = re.compile(rf"\b(?:{others}|quotation|quote|challan|delivery|due|way|ack|lr)\b", re.I)
    # At the start of a line or after a number, so "Due Date" and "Supply Date" do not match.
    return _dates(lines, r"(?:^\s*|(?<=\d)\s+|\s{3,}|\|\s*|/\w+\s+)(?:date(?:\s+of\s+issue)?|dated|issue\s+date)",
                  lambda before, previous: other.search(before) or other.search(previous))


_MONEY = re.compile(r"(?<![\w.,/\-])(₹\s*|Rs\.?\s*|INR\s*)?(\d[\d,]*(?:\.\d{1,2})?)(?!\.?\d|[\w%])", re.I)
_GROUPED = re.compile(r"(?:\d{1,9}|\d{1,3}(?:,\d{2,3})*,\d{3})(?:\.\d+)?")      # not "9800000000,9811111111"
# What is really owed when the bill was rounded to the rupee.
_ROUNDED = re.compile(r"\b(?:total\s+(?:amount\s+)?(?:after\s+round(?:ing|\s*off)|rounded)"
                      r"|round(?:ed|'?d)\s+(?:off\s+)?total)\b", re.I)
_TOTAL = re.compile(
    r"\b(?:grand\s+total|nett?\s+total|nett?\.?\s+(?:payable|invoice|bill)?\s*(?:amount|amt|value|total)\b\.*|to\s+pay"
    r"|cnn(?:o|umber)\.?\s+others(?:\s+roff)?(?=\s+[1-9])"      # a common Indian billing program prints the total here
    r"|total\s+(?:invoice\s+|order\s+)?(?:amount|amt\.?|value|payable)|(?:invoice|order|po)\s+(?:total|value|amount)"
    r"|(?:amount|net)\s+payable|(?:amount|balance)\s+due)\b", re.I)
_SHORT_TOTAL = re.compile(r"(?:^|\s{3,})am(?:oun)?t\.?\s*:", re.I)        # "Amt.:1082.00 /DBT"
_PLAIN_TOTAL = re.compile(r"^\W*total\b", re.I)
_NOT_TOTAL = re.compile(
    r"sub\s*-?\s*total|taxable|before|excl|words|discount|advance|\bpaid\b|\b(?:gst|tax)\s+(?:total|amount)"
    r"|total\s+in(?:cluded|cl\.?)?\s+(?:of\s+)?gst|total\s+(?:sales?\s+)?(?:item|qty)"
    r"|total\s+(?:[csi]?gst|tax|qty|quantity|items?|nos|weight|pieces)\b|\d\s*(?:lakhs?|lacs?|crores?|cr(?!\.?\s*note))\b", re.I)
_FOREIGN = re.compile(r"(?<!\w)[$€£]\s?\d|\d\s?[€£]|\b(?:USD|EUR|GBP|AED)\b")


def _amounts(lines: list[str]) -> list[float]:
    """Labelled totals. The largest number on the page may be something else, such as insurance cover."""
    if any(_FOREIGN.search(x) for x in lines):
        return []
    for label in (_ROUNDED, _TOTAL, _SHORT_TOTAL, _PLAIN_TOTAL):
        found = []
        for i, line, m in ((i, x, m) for i, x in enumerate(lines) for m in label.finditer(x)):
            # Tax amounts are often printed earlier on the same line, so look only near this label.
            if _NOT_TOTAL.search(line[max(0, m.start() - 12):]):
                continue
            rest = line[m.end():]
            if not re.search(r"\d", rest) and i + 1 < len(lines) and _MONEY.fullmatch(lines[i + 1].strip()):
                rest = lines[i + 1].strip()
            money = [(sign, n) for sign, n in _MONEY.findall(rest) if _GROUPED.fullmatch(n)]
            # In "Total 4 Nos Rs. 1,85,000" only the second number is written as money.
            marked = [n for sign, n in money if sign] or [n for _, n in money if "," in n or "." in n] \
                or [n for _, n in money if label is not _PLAIN_TOTAL or (len(money) == 1 and len(n) > 3)]      # "Total 2" counts items
            values = {v for v in map(_parse_amount, marked) if v}
            if len(values) == 1:
                found += values
        if found:
            return found
    return []


_TAX_ROW = re.compile(r"^\W*(?:[CSI]?GST|IGST)\s*\d{1,2}(?:\.\d+)?\s*%\s+(.*)", re.I)


def _tax_table_total(lines: list[str]) -> list[float]:
    """
    The printed total of a bill whose tax table reads "GST 12%  taxable  CGST  SGST  IGST  net ...".
    Used only when every row adds up and a total matching their sum ends one of them.
    """
    net, printed = 0.0, set()
    for line in lines:
        row = _TAX_ROW.match(line)
        if not row:
            continue
        numbers = [float(n.replace(",", "")) for n in re.findall(r"(?<![\d.,])\d[\d,]*\.\d{2}(?![\d.])", row[1])]
        if len(numbers) < 5 or abs(sum(numbers[:4]) - numbers[4]) > 0.05:
            return []
        net += numbers[4]
        if len(numbers) > 5:        # the bill total ends one of the rows
            printed.add(numbers[-1])
    close = {n for n in printed if abs(n - net) < 1}
    return list(close) if len(close) == 1 else []


_UNITS = {w: n for n, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen"
    " seventeen eighteen nineteen".split())}
_UNITS |= {w: 10 * n for n, w in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split(), 2)}
_SCALES = {"hundred": 100, "thousand": 1000, "lakh": 100_000, "lakhs": 100_000, "lac": 100_000, "lacs": 100_000,
           "crore": 10_000_000, "crores": 10_000_000}
_WORDED = re.compile(r"((?:(?:%s)\b[\s\-]*(?:and\s+)?)+)(paise|only|rupees)?" % "|".join([*_UNITS, *_SCALES]), re.I)


def _in_words(lines: list[str]) -> list[float]:
    """The total written in words: "Rupees One Lakh Eighty Five Thousand Only"."""
    found = []
    for line in lines:
        start = re.search(r"\b(?:rupees|rs|inr|in\s+words)\b", line, re.I)
        if not start or not re.search(r"\bonly\b", line, re.I) or re.search(r"\bpaise\b", line, re.I):
            continue        # without "Only" the end may be cut off, and paise are read from the figures
        said = re.split(r"\bonly\b", line[start.end():], maxsplit=1, flags=re.I)[0]
        parts = [m[1] for m in _WORDED.finditer(said)]
        rest = re.sub(r"\b(?:rupees|rs|inr|and)\b|[^a-z]", " ", _WORDED.sub(" ", said), flags=re.I)
        if len(parts) != 1 or rest.strip():
            continue        # a word was misread, so the number would be wrong
        total = group = 0
        for word in re.findall(r"[a-z]+", parts[0].lower()):
            if word in _UNITS:
                group += _UNITS[word]
            elif word == "hundred":
                group = (group or 1) * 100
            elif word != "and":
                total, group = total + (group or 1) * _SCALES[word], 0
        found.append(float(total + group))
    return found


_BUYER = r"(?:bill(?:ed)?\s+to|invoice\s+to|sold\s+to|buyer|customer|client)"
_CLIENT_LABELS = {
    "invoice": (_BUYER, r"(?:to|m/s\.?|(?:cust(?:omer)?|party)\s*name)"),
    # "To:" on an order is the supplier, which is us, so it is not used.
    "purchase_order": (_BUYER, r"(?:purchaser|ordered\s+by|from)"),
    "delivery_proof": (_BUYER, r"(?:consignee|deliver(?:ed|y)?\s+to|ship(?:ped)?\s+to|to)"),
}
_NEXT_LABEL = re.compile(
    r"\s{2,}|\s+(?=(?:invoice|gstin|gst|p\.?o|challan|date|phone|mobile|ph|email|ship\s+to|due|state)"
    r"(?:\s*(?:no|number|date))?\s*[.:#])|,", re.I)
_NOT_A_NAME = re.compile(r"^(?:ship|bill|deliver|invoice|date|gst|address|name|phone|p\s?code|p\.?o\b|no\b)", re.I)


def _clients(lines: list[str], kind: str) -> list[str]:
    for label in _CLIENT_LABELS[kind]:
        # "Bill To Apex" needs no colon. "Buyer's order" and "To be paid" must not match.
        gap = r"(?:\s*[:,\-–]\s*|\s+)" if label == _BUYER else r"(?:\s*[:,\-–]\s*|(?<=m/s)\s+|(?<=m/s\.)\s*)"
        start = re.compile(rf"\s*{label}(?:\s+name)?(?:\s*\([^)]*\))?({gap}|\s*$)(.*)", re.I)
        found = []
        for i, whole in enumerate(lines):
            line, m = whole, start.match(whole)
            if not m:       # the buyer is often printed to the right of the seller
                line, m = next(((c, x) for c in _CELLS.split(whole)[1:] if (x := start.match(c)) and x[2]), (whole, None))
            if not m or (re.match(r"\s*(?:buyer|customer|client)\b", line, re.I) and m[1].isspace() and m[2]):
                continue
            name = m[2] or next((x for x in lines[i + 1:i + 3] if x.strip()), "")
            name = re.sub(r"^\s*(?:M/s\.?\s*)?(?:\d+\s*=\s*)?", "", name, flags=re.I).strip()
            name = _NEXT_LABEL.split(name)[0].strip(" ;:-")
            if 2 <= len(name) <= 80 and re.search(r"[^\W\d_]{2}", name) and not _NOT_A_NAME.match(name):
                found.append(name)
        if found:
            return found
    return []


def _terms(lines: list[str], fields: dict) -> list[int]:
    found = []
    for line in lines:
        found += re.findall(r"\bnet[\s-]*(\d{1,3})(?=\s*(?:days?\b|$|[;)]))", line, re.I)
        if re.search(r"\b(?:pay\w*|credit|due)\b", line, re.I) and not re.search(r"interest|penalty", line, re.I):
            found += re.findall(r"\b(\d{1,3})\s*days?\b", line, re.I)
    if not found and "issue_date" in fields:
        issued = date.fromisoformat(fields["issue_date"])
        found = [(date.fromisoformat(d) - issued).days for d in _dates(lines, r"\b(?:payment\s+)?due\s+(?:date|on|by)")]
    return [int(n) for n in found if 1 <= int(n) <= 365]


def _read_fields(kind: str, lines: list[str]) -> tuple[dict, list[str]]:
    fields: dict[str, str | float | int] = {}
    warnings: list[str] = []

    def put(key: str, label: str, values: list) -> None:
        different = {str(v).casefold(): v for v in values}
        if len(different) == 1:
            fields[key] = values[0]
        elif different:
            show = (lambda v: show_date(date.fromisoformat(v))) if key.endswith("_date") else \
                (lambda v: format_inr(v, paise=True)) if key == "amount" else str
            shown = ", ".join(show(v) for v in list(different.values())[:4])
            warnings.append(f"Found more than one {label} ({shown}), so none was used.")

    put("invoice_no", "invoice number", _numbers(lines, _INVOICE_NO))
    order_label = rf"(?:{_PO_NO}|\border{_NO})" if kind == "purchase_order" else _PO_NO
    put("po_no", "order number", _numbers(lines, order_label))
    put("client", "client name", _clients(lines, kind))
    put("po_date", "order date", _own_date(
        lines, r"p\.?\s?o\.?|(?:purchase|work|service|buyer'?s?)?\s*order", order_label,
        "invoice" if kind == "purchase_order" else None))
    if kind in ("invoice", "purchase_order"):
        labelled, worded = _amounts(lines), _in_words(lines)
        # The words settle it when a page shows several totals, such as one before rounding.
        agreed = [v for v in worded if any(abs(v - x) < 1 for x in labelled)]
        put("amount", "total amount", agreed or [*labelled, *worded] or _tax_table_total(lines))
    if kind == "invoice":
        put("issue_date", "invoice date", _own_date(lines, "invoice|bill|inv", _INVOICE_NO, r"p\.?o|order"))
    if kind != "delivery_proof":
        put("terms_days", "payment period", _terms(lines, fields))
    else:
        put("delivery_date", "delivery date",
            _dates(lines, _RECEIVED, lambda before, _: _NOT_YET.search(before)))
        sent = _dates(lines, r"\b(?:challan|grn|e\s*-?\s*way\s*bill|dispatch|despatch)\s*date")
        if "delivery_date" not in fields and sent:
            # The law counts from acceptance, and goods can arrive days after the challan is written.
            warnings.append(f"The document is dated {show_date(date.fromisoformat(sent[0]))}, "
                            "but it does not say when the goods were received.")
    return fields, warnings


def _split(text: str) -> list[str]:
    return [re.sub(r"\s{4,}", "   ", x[:_MAX_LINE]) for x in text.split("\n")[:_MAX_LINES]]


def _read_text(text: str) -> ParsedDocument:
    lines = _split(text)
    # One stray date in a letter is not a chat, unless the file starts with it.
    first = next((x for x in lines if x.strip()), "")
    if _CHAT_LINE.match(first) or sum(bool(_CHAT_LINE.match(x)) for x in lines) >= 2:
        return ParsedDocument(kind="messages", text=text)
    kind, warnings = _classify(lines)
    if kind == "other":
        return ParsedDocument(kind="other", text=text, warnings=tuple(warnings))
    fields, more = _read_fields(kind, lines)
    unread = unread_fields(kind, fields)
    return ParsedDocument(kind=kind, text=text, fields=fields,
                          warnings=(*warnings, *more, *((unread,) if unread else ())))


def read_invoice(filename: str, data: bytes) -> ParsedDocument:
    """Read a file the owner says is an invoice, even if it has no clear title. The owner checks the values."""
    parsed = read_document(filename, data)
    if not parsed.text:
        return parsed
    lines = _split(parsed.text)
    fields, warnings = _read_fields("invoice", lines)
    if "issue_date" not in fields and (only := _only_date(lines)):
        fields["issue_date"] = only
        warnings.append("The invoice date has no label, so please check it.")
    if parsed.kind != "invoice":
        warnings.insert(0, "This does not look like a normal invoice. Please check it.")
    unread = unread_fields("invoice", fields)
    scan = tuple(w for w in parsed.warnings if "scan" in w or "hard to read" in w)
    return ParsedDocument(kind="invoice", text=parsed.text, fields=fields,
                          warnings=(*scan, *warnings, *((unread,) if unread else ())))


def _only_date(lines: list[str]) -> str | None:
    """The date, if the whole page has just one and it is not a due, order or delivery date."""
    found = set()
    for line in lines:
        for m in re.finditer(rf"(?<![\d/.\-]){_DATE}", line):
            day = _to_date(m[0])
            if day:
                if re.search(r"\b(?:due|deliver\w*|order|p\.?o|valid|expir\w*|before|from|until)\b", line, re.I):
                    return None
                found.add(day)
    return found.pop().isoformat() if len(found) == 1 else None


# ── Customers already in the ledger ───────────────────────────────────

_COMPANY_ENDING = re.compile(r"(?:\s+(?:stores?|pvt\.?|private|ltd\.?|limited|llp|co\.?|company|and|&))+\s*$", re.I)


def _core_name(name: str) -> str:
    """The name without "Pvt Ltd" or "Stores", which bills often drop. Kept whole if one word would be left."""
    short = _COMPANY_ENDING.sub("", name)
    return _letters(short) if len(short.split()) >= 2 else _letters(name)


def _letters(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.casefold())


def match_client(text: str, known: Iterable[str]) -> str | None:
    """
    The one ledger customer named on the page, allowing for a few misread letters.
    None if no name is close enough, or if two are.
    """
    cells = [c for line in _split(text)[:60] for c in map(_letters, _CELLS.split(line)) if c]
    scores: dict[str, float] = {}
    for name in dict.fromkeys(known):
        want = _core_name(name)
        if len(want) < 5:
            continue            # a short name turns up inside other words
        best = 0.0
        for cell in cells:
            if want in cell:
                best = 1.0
                break
            for i in range(max(1, len(cell) - len(want) + 1)):
                best = max(best, SequenceMatcher(None, want, cell[i:i + len(want)], autojunk=False).ratio())
        if best >= 0.88:
            scores[name] = best
    if not scores:
        return None
    first, *rest = sorted(scores, key=scores.get, reverse=True)
    # "Apex Builders" is inside "Apex Builders North", so the longer exact name wins.
    if rest and scores[rest[0]] >= scores[first] - 0.05:
        exact = [n for n, v in scores.items() if v == 1.0]
        longest = max(exact, key=lambda n: len(_core_name(n)), default=None)
        if longest and all(_core_name(n) in _core_name(longest) for n in scores):
            return longest
        return None
    return first
