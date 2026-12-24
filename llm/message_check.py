# llm/message_check.py
# Checks a message against one recovery case before the owner sees or sends it.
# Fixed rules only, no AI: the same text always gets the same answer.
#
# grounding.py asks "did our engines produce this number anywhere?". That lets
# another customer's correct amount through. Here every number must belong to
# this customer's invoice.
#
# When a number cannot be placed we report it. A false alarm costs the owner a
# second look; a wrong amount sent to a customer costs much more.
#
# What this cannot see:
#   - day counts in Hindi words ("पैंतीस दिन") and dates like "next Monday"
#   - a customer's name rewritten in Hindi letters, or a shortened name
#   - an allowed amount with the wrong label (the total called "interest")
#   - polite-sounding threats that use none of the listed words

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date, timedelta

from core.recovery import RecoveryCase

# Half a rupee covers rounding by format_inr and nothing more.
_TOLERANCE = 0.5

# ── Reading text ──────────────────────────────────────────────────────

_MONTHS = {
    r"jan(?:uary)?|जनवरी": 1, r"feb(?:ruary)?|फरवरी": 2, r"mar(?:ch)?|मार्च": 3,
    r"apr(?:il)?|अप्रैल": 4, r"may|मई": 5, r"june?|जून": 6, r"july?|जुलाई": 7,
    r"aug(?:ust)?|अगस्त": 8, r"sep(?:t(?:ember)?)?|सितंबर|सितम्बर": 9,
    r"oct(?:ober)?|अक्टूबर|अक्तूबर": 10, r"nov(?:ember)?|नवंबर|नवम्बर": 11,
    r"dec(?:ember)?|दिसंबर|दिसम्बर": 12,
}
_MONTH = rf"(?P<m>{'|'.join(_MONTHS)})(?![a-z])\.?"
_DAY   = r"(?<!\d)(?P<d>\d{1,2})(?!\d)(?:st|nd|rd|th)?"
_YEAR  = r"(?P<y>\d{4})(?!\d|,\d)"

# Numeric dates are read day first, as in India.
_DATES = [re.compile(p, re.I) for p in (
    r"(?<!\d)(?P<y>\d{4})-(?P<m>\d{1,2})-(?P<d>\d{1,2})(?!\d)",
    r"(?<!\d)(?P<d>\d{1,2})[/.-](?P<m>\d{1,2})[/.-](?P<y>\d{4}|\d{2})(?!\d)",
    r"(?<![\d,.])(?P<d>\d{1,2})/(?P<m>\d{1,2})(?!\d)",
    rf"{_DAY}[\s,/-]*(?:of\s+)?{_MONTH}(?:[\s,/-]*{_YEAR}|\s*[-/']\s*(?P<y2>\d{{2}})(?!\d))?",
    rf"(?<![a-z]){_MONTH}\s*{_DAY}(?:[\s,]+{_YEAR})?",
    rf"(?<![a-z]){_MONTH}[\s,]*{_YEAR}",
)]

_NUM   = r"\d+(?:,\d+)*(?:\.\d+)?"
_UNITS = {
    r"lakhs?|lacs?|l|लाख": 100_000, r"crores?|cr|करोड": 10_000_000,
    r"thousand|hazaar|hazar|k|हजार": 1_000, r"million|mn": 1_000_000, r"hundred|सौ": 100,
}
_UNIT    = rf"(?:{'|'.join(_UNITS)})(?![a-z])"
_PART    = re.compile(rf"({_NUM})\s*({_UNIT})?", re.I)
_AMOUNT  = re.compile(
    rf"(?P<cur>₹|(?<![a-z])rs\.?|(?<![a-z])inr|रु\.?|रुपये|रुपए)?\s*"
    rf"(?P<n>{_NUM}\s*{_UNIT}(?:\s+{_NUM}\s*{_UNIT})*|{_NUM})", re.I)
_PERCENT = re.compile(rf"({_NUM})\s*(?:%|per\s?cent|pct|प्रतिशत|फीसदी)", re.I)
_PERIOD  = re.compile(
    r"(?P<n>\d+)[\s-]*(?P<unit>days?|weeks?|months?|din|hafte|mahine|दिन|हफ्त|सप्ताह|महीन)"
    r"(?P<late>\s*(?:overdue|late|past\s+(?:the\s+)?due)|(?:ों)?\s*(?:की|से|का)?\s*(?:देरी|लेट|देर))?", re.I)
_WORDS = ("one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|fifteen|twenty|"
          "thirty|forty|fifty|sixty|seventy|eighty|ninety|hundred")
_PERIOD_IN_WORDS = re.compile(rf"\b(?:{_WORDS})\b(?:[\s-]+(?:{_WORDS}))*[\s-]+(?:days?|weeks?|months?)\b", re.I)
_AMOUNT_IN_WORDS = re.compile(r"(?:\S+\s+)?(?:\b(?:lakhs?|lacs?|crores?|thousand|hazaar)\b|लाख|करोड|हजार)", re.I)


def _plain(text: str) -> str:
    """One spelling for each letter and digit, so ०-९ and फ़/फ compare equal."""
    text = unicodedata.normalize("NFKD", text)
    text = re.sub("[\u093c\u200b-\u200f\u2060\ufeff]", "", text)     # nukta, invisible marks
    return "".join(str(unicodedata.decimal(c)) if c.isdecimal() else c for c in text)


def _lookup(table: dict[str, int], word: str) -> int:
    return next(v for p, v in table.items() if re.fullmatch(p, word, re.I))


def _amount_value(text: str) -> float:
    """'1,85,000' or '1.85 lakh' or '1 lakh 85 thousand'."""
    return round(sum(
        float(n.replace(",", "")) * (_lookup(_UNITS, unit) if unit else 1)
        for n, unit in _PART.findall(text)
    ), 2)


@dataclass
class _Found:
    """Each item keeps the words as written, for the message to the owner."""
    dates: list[tuple[str, int | None, int, int | None, str]] = field(default_factory=list)  # raw, d, m, y, words before
    percents: list[tuple[str, float]] = field(default_factory=list)
    periods: list[tuple[str, int, bool, bool]] = field(default_factory=list)    # raw, n, in days, says late
    amounts: list[tuple[str, float, bool]] = field(default_factory=list)        # raw, value, clearly money
    in_words: list[str] = field(default_factory=list)


def _read(text: str) -> _Found:
    """
    Take out dates, percentages, periods and amounts, in that order.
    Each match is blanked, so the 14 in "14 May" is not read again as money.
    """
    found = _Found()

    def take(pattern: re.Pattern, keep) -> None:
        nonlocal text
        for m in pattern.finditer(text):
            keep(m)
        text = pattern.sub(lambda m: " " * len(m.group()), text)

    def keep_date(m: re.Match) -> None:
        g = m.groupdict()
        year = g.get("y") or g.get("y2")
        year = int(year) + (2000 if len(year) == 2 else 0) if year else None
        month = int(g["m"]) if g["m"].isdigit() else _lookup(_MONTHS, g["m"])
        before = text[max(0, m.start() - 20):m.start()]
        found.dates.append((m.group().strip(), int(g["d"]) if g.get("d") else None, month, year, before))

    for pattern in _DATES:
        take(pattern, keep_date)
    take(_PERCENT, lambda m: found.percents.append((m.group(), float(m[1].replace(",", "")))))
    take(_PERIOD, lambda m: found.periods.append(
        (m.group().strip(), int(m["n"]), m["unit"].lower() in ("day", "days", "din", "दिन"), bool(m["late"]))))
    take(_PERIOD_IN_WORDS, lambda m: found.in_words.append(m.group()))
    take(re.compile(r"^\s*\d{1,2}[.)]\s", re.M), lambda m: None)                # list numbering
    take(_AMOUNT, lambda m: found.amounts.append(
        (m.group().strip(), _amount_value(m["n"]), bool(m["cur"]) or not re.fullmatch(_NUM, m["n"]))))
    take(_AMOUNT_IN_WORDS, lambda m: found.in_words.append(m.group()))
    return found


def _near(value: float, allowed) -> bool:
    return any(abs(value - a) <= _TOLERANCE for a in allowed)


# ── Names ─────────────────────────────────────────────────────────────

_SUFFIX = re.compile(r"(?:[\s,]+(?:pvt|private|ltd|limited|llp|inc)\.?)+$", re.I)


def _name_key(name: str) -> str:
    """Customers are often written without 'Pvt Ltd', so compare without it."""
    name = _plain(name).strip()
    return " ".join((_SUFFIX.sub("", name) or name).lower().split())


def _names_pattern(keys) -> re.Pattern:
    """Longest first, so 'Apex Builders' is not read as the customer 'Apex'."""
    options = [r"\s+".join(map(re.escape, k.split())) for k in sorted(keys, key=len, reverse=True) if k]
    return re.compile(rf"(?<!\w)(?:{'|'.join(options) or r'(?!)'})(?!\w)", re.I)


# ── Wording that must not go out in the owner's name ──────────────────
# Kept short on purpose. Three groups, each a real risk to the owner:
#   1. Police or crime: a late payment is a civil matter, and such threats can
#      themselves be an offence.
#   2. Insults and threats: calling a customer a cheat in writing can be defamation.
#   3. "We have filed a case": this app only prepares papers, so it is not true.

_POLICE = re.compile(
    r"\b(?:police|pulis|criminal|arrest(?:ed)?|jail|prison|(?-i:FIR))\b|\bF\.I\.R"
    r"|पुलिस|एफआईआर|जेल|गिरफ्तार|अपराध|आपराधिक", re.I)
_ABUSE = re.compile(
    r"\b(?:fraud\w*|cheat\w*|thief|thieves|theft|liar|scam\w*|crook\w*|defaulter\w*|blacklist\w*"
    r"|or else|consequences|take you to court|drag you|expose you|teach you a lesson"
    r"|dhokh?[ae]\w*|chor|beimaa?n\w*|anjaa?m|dekh l[eu]\w*ge)\b"
    r"|धोखा|धोखे|(?<![\u0900-\u097f])चोर|बेईमान|(?<![\u0900-\u097f])ठग|डिफॉल्टर|अंजाम|देख लेंगे|देख लूंगा", re.I)
# "In case payment has been sent" is ordinary politeness, not a court case.
_CASE_EN = r"\b(?:(?<!in )case|complaint|claim|suit|petition|fir|legal (?:action|proceedings|notice))\b"
_DONE_EN = r"(?:filed|lodged|registered|initiated|started|submitted|served|sent)\b"
_FILED = re.compile(
    rf"{_CASE_EN}[^.\n।]{{0,30}}\b(?:has|have|was|been|already)\s+(?:already\s+|now\s+|been\s+)*{_DONE_EN}"
    rf"|(?:\b(?:have|has|had|we|i|already)|'ve|’ve)\s+(?:already\s+|now\s+)*{_DONE_EN}[^.\n।]{{0,30}}{_CASE_EN}"
    r"|\b(?:case|mukadma|complaint|shikayat|claim)\b[^.\n]{0,30}\b(?:file|darj|dayar)\s+"
    r"(?:(?:kar\w*|ho)\s+(?:di|diya|chuk\w*|gay\w*|gai)|(?:ki|kiya)\s+(?:hai|gay\w*|gai))\b"
    r"|(?:केस|मुकदमा|शिकायत|दावा|मामला)[^.\n।]{0,30}(?:दर्ज|दायर|फाइल)\s+"
    r"(?:(?:कर\S*|हो)\s+(?:दि|दी|चुक|गई|गया)|(?:की|किया)\s+(?:है|गई|गया|जा चुक))", re.I)
_NEGATION = re.compile(r"\b(?:not|never|nahi\w*)\b|नहीं", re.I)


def _wording_problems(text: str) -> list[str]:
    problems = []
    if m := _POLICE.search(text):
        problems.append(f'"{m.group()}" brings in police or crime. A late payment is a civil matter; remove it.')
    if m := _ABUSE.search(text):
        problems.append(f'"{m.group()}" sounds like a threat or an insult. Remove it.')
    if any(not _NEGATION.search(m.group()) for m in _FILED.finditer(text)):
        problems.append("It says a case or legal step has already been taken. Nothing in this case shows that.")
    return problems


# ── Checking one message ──────────────────────────────────────────────

def _blank_references(text: str, case: RecoveryCase) -> str:
    """Remove numbers that are only labels: invoice and PO numbers, Udyam number, the Act's year."""
    text = re.sub(r"(\bact|अधिनियम)[\s,]*(?:of\s+)?2006(?!\d)", r"\1", text, flags=re.I)
    refs = [case.enterprise.udyam_number]
    for doc in case.documents:
        refs += [doc.fields.get("invoice_no"), doc.fields.get("po_no")]
    for ref in {_plain(str(r)).strip() for r in refs if r}:
        if not ref:
            continue
        # An invoice numbered "35" must not excuse "35 days", so a bare number
        # counts as a label only straight after a word like "invoice no."
        label = r"((?:invoice|bill|po|order|no|number|बिल|नंबर|संख्या)\.?\s*[:#]?\s*|#\s*)" if ref.isdigit() else r"()"
        text = re.sub(rf"{label}(?<![\w,.]){re.escape(ref)}(?!\w|,\d)", r"\1 ", text, flags=re.I)
    return text


def check_message(
    text: str,
    case: RecoveryCase,
    extra_allowed: set[float] = frozenset(),
    other_clients: tuple[str, ...] = (),
) -> list[str]:
    """
    Problems in a message to this case's customer, in plain words. Empty means none found.

    extra_allowed: figures already worked out for this case (interest, total, yearly rate).
    other_clients: customers whose names must not appear.
    """
    inv = case.invoice
    due = inv.issue_date + timedelta(days=inv.terms_days)
    overdue = (case.as_of - due).days
    problems: list[str] = []
    text = _plain(text)

    # Names go first: "24x7 Traders" is not a number and "Police Canteen" is not a threat.
    own = {_name_key(inv.client), _name_key(case.enterprise.name)}
    others = {_name_key(n): n for n in other_clients if _name_key(n) not in own}

    def drop_name(m: re.Match) -> str:
        key = " ".join(m.group().lower().split())
        if key in others:
            problems.append(f"It names another customer, {others[key]}.")
        return " " * len(m.group())

    text = _names_pattern(own | set(others)).sub(drop_name, text)
    text = _blank_references(text, case)
    problems += _wording_problems(text)
    found = _read(text)

    for raw, value, is_money in found.amounts:
        if not _near(value, {inv.amount, *extra_allowed}):
            problems.append(f'The {"amount" if is_money else "number"} "{raw}" does not match this invoice.')

    known: set[date] = {inv.issue_date, due, case.as_of}
    if case.facts.delivery_date:
        known.add(case.facts.delivery_date)
    for raw, d, m, y, before in found.dates:
        same = {k for k in known if k.month == m and d in (None, k.day) and y in (None, k.year)}
        if not same:
            problems.append(f'The date "{raw}" is not a date in this case.')
        elif re.search(r"\bdue(?:\s+date)?(?:\s+(?:on|by|is|was))*[\s:]*$", before, re.I) and due not in same:
            problems.append(f'It gives "{raw}" as the due date, but payment was due on {due.day} {due:%b %Y}.')

    for raw, n, in_days, says_late in found.periods:
        right = {overdue} if says_late else {overdue, inv.terms_days, (case.as_of - inv.issue_date).days}
        if not in_days or n not in right:
            problems.append(f'"{raw}" does not match the days in this case.')

    for raw, value in found.percents:
        if not any(abs(value - a) < 0.005 for a in extra_allowed):
            problems.append(f'The percentage "{raw}" is not part of this case.')

    for raw in found.in_words:
        problems.append(f'"{raw}" is a figure in words, which cannot be checked. Write it in digits.')

    return list(dict.fromkeys(problems))


# ── Checking an answer about several customers ────────────────────────

def _short_names(names) -> dict[str, str]:
    """'Metro' for 'Metro Interiors', only when no other customer starts the same way."""
    first = [_name_key(n).split()[:1] for n in names]
    return {f[0]: n for n, f in zip(names, first) if f and len(f[0]) >= 4 and first.count(f) == 1}


def check_answer(text: str, amounts_by_client: dict[str, set[float]]) -> list[str]:
    """
    Flag an amount given to the wrong customer: "Metro Interiors owes ₹1,85,000"
    when only Apex Builders owes that.

    Works one sentence at a time and only when it names exactly one customer.
    Limits, chosen so that good answers are not blocked:
      - no name, or several names, in the sentence: nothing is flagged, so
        "Metro is late. They owe ₹1,85,000." gets through;
      - an amount no customer has is left to grounding.py;
      - "Once Metro pays, ₹1,85,000 is still open" is flagged, though it may be true.
    """
    keys = {_name_key(n): n for n in amounts_by_client}
    # The full name wins over a short one that is spelled the same.
    lookup = {**_short_names(list(amounts_by_client)), **keys}
    pattern = _names_pattern(lookup)
    problems: list[str] = []

    text = _plain(text)
    # These full stops do not end a sentence.
    text = re.sub(r"\b(rs|pvt|ltd|no|mr|mrs|ms)\.", r"\1 ", text, flags=re.I)
    for sentence in re.split(r"(?<=[.!?।])\s+|[\n।]", text):
        named = {lookup[" ".join(m.group().lower().split())] for m in pattern.finditer(sentence)}
        if len(named) != 1:
            continue
        name = named.pop()
        for raw, value, _ in _read(pattern.sub(" ", sentence)).amounts:
            if _near(value, amounts_by_client[name]):
                continue
            owners = [n for n, amounts in amounts_by_client.items() if n != name and _near(value, amounts)]
            if owners:
                problems.append(f'"{raw}" belongs to {" / ".join(owners)}, not {name}.')
    return list(dict.fromkeys(problems))


_DAYS_LATE = re.compile(
    r"(\d+)\s*days?\s+(?:overdue|late|past\s+(?:the\s+|its\s+|their\s+)?due|beyond\s+(?:the\s+|its\s+)?due)"
    r"|(?:overdue|late|delayed)\s+by\s+(?:about\s+)?(\d+)\s*days?"
    r"|(\d+)\s*दिन(?:ों)?\s+(?:से\s+)?(?:लेट|देर|विलंब|बकाया|overdue|late)", re.I)


def wrong_days_late(text: str, days_overdue: set[int]) -> list[str]:
    """
    Flag "65 days overdue" when 65 is the invoice's age and it is 35 days overdue.
    Both numbers are real, so grounding.py alone lets the mistake through.
    """
    said = [int(next(filter(None, m.groups()))) for m in _DAYS_LATE.finditer(text)]
    return [f"No invoice is {n} days overdue." for n in dict.fromkeys(said) if n not in days_overdue]


def summary_problems(summary: dict, result) -> list[str]:
    """Mistakes in the dashboard summary that a check of the numbers alone would miss."""
    text = "\n".join(str(v) for v in summary.values())
    amounts: dict[str, set[float]] = {}
    totals: dict[str, float] = {}
    for a in result.anomalies.anomalies:
        amounts.setdefault(a.client, set()).add(a.invoice_amount)
        totals[a.client] = totals.get(a.client, 0.0) + a.invoice_amount
    for client, total in totals.items():
        amounts[client].add(total)
    return wrong_days_late(text, {a.days_overdue for a in result.anomalies.anomalies}) + check_answer(text, amounts)
