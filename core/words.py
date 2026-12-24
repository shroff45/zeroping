# core/words.py
# The words a shop owner sees for the engines' internal codes. One place, so
# every screen and answer uses the same ones.

from __future__ import annotations

from core.schemas import Anomaly

RISK   = {"CRITICAL": "Critical", "HIGH": "High", "MODERATE": "Medium", "LOW": "Low"}
LATE   = {"ANOMALY": ("🔴", "Unusually late"), "WATCH": ("🟡", "Keep an eye on it"), "NORMAL": ("🟢", "Normal for them")}
GST    = {"OVERDUE": "Overdue", "URGENT": "Due soon", "UPCOMING": "Coming up", "FUTURE": "Later"}
SCORES = {          # keys of LiquidityResult.components
    "runway": "How long your cash lasts",
    "quick_r": "Cash and money owed to you, against your bills",
    "dso": "How fast customers pay",
    "rec_qual": "How reliable the money owed to you is",
}


def days(n: float) -> str:
    n = round(n)
    return "1 day" if n == 1 else f"{n} days"


def invoice_status(a: Anomaly) -> tuple[str, str, str]:
    """(icon, status, one sentence saying why) for one open invoice."""
    icon, status = LATE[a.severity]
    age = f"it is now day {a.days_since_issue}"
    if a.severity == "NORMAL" and a.days_overdue <= 0:
        return icon, "Not late", "It is not past its due date."
    if a.t_anomaly == 0:
        late = f"{days(a.days_overdue)} late. " if a.days_overdue else ""
        if a.severity == "ANOMALY":
            return icon, "Very late", late.strip()
        return icon, status, f"{late}There are too few past payments to know what is normal for them."
    if a.severity == "ANOMALY" and not a.unusual:
        return icon, "Very late", f"{days(a.days_overdue)} late, though they often pay late."
    return icon, status, f"They usually pay in about {days(a.mean_days)}, and {age}."
