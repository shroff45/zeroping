# data/invoice_parser.py
# Small helpers for reading PDF text, amounts and dates. Used by data/documents.py.

from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from io import BytesIO

import pypdf

_AMT_STRIP = re.compile(r"[₹\s,]|Rs\.?\s*", re.UNICODE)

# ── Date formats ──────────────────────────────────────────────────────
_DATE_FMTS = [
    "%d/%m/%Y", "%d-%m-%Y", "%Y-%m-%d",
    "%d %b %Y", "%d-%b-%Y", "%d %B %Y",
    "%B %d, %Y", "%b %d, %Y",
    "%d/%m/%y", "%d-%m-%y",
]


def _extract_text(data: bytes) -> str:
    return "\n".join(page.extract_text() or "" for page in pypdf.PdfReader(BytesIO(data)).pages)


def _parse_amount(raw: str) -> float | None:
    cleaned = _AMT_STRIP.sub("", raw).strip()
    if not cleaned:
        return None
    try:
        return float(Decimal(cleaned))
    except (InvalidOperation, ValueError):
        return None


def _parse_date(raw: str) -> date | None:
    raw = raw.strip()
    for fmt in _DATE_FMTS:
        try:
            return datetime.strptime(raw, fmt).date()
        except ValueError:
            continue
    return None
