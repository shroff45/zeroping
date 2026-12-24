# engine/gst.py
# Upcoming monthly GSTR-3B returns. Assumes a monthly filer and no extension.

from datetime import date, timedelta

from core.config import GSTR3B_DUE_DAY, GST_UPCOMING_DAYS, GST_URGENT_DAYS
from core.schemas import CompanySnapshot, GSTCalendar, GSTEvent


def gst_calendar(snap: CompanySnapshot) -> GSTCalendar:
    """
    Returns due within 90 days. Past ones are left out, because the app cannot
    know whether they were filed.
    """
    events = []
    for offset in range(4):
        years, month0 = divmod(snap.as_of.month - 1 + offset, 12)
        due = date(snap.as_of.year + years, month0 + 1, GSTR3B_DUE_DAY)
        days = (due - snap.as_of).days
        if not 0 <= days <= 90:
            continue
        covers = due.replace(day=1) - timedelta(days=1)   # the month before
        events.append(GSTEvent(
            description=f"GSTR-3B for {covers:%b %Y}",
            due_date=due,
            amount=next((p.amount for p in snap.payables
                         if p.category == "tax" and p.due_date == due), None),
            days_until_due=days,
            urgency="URGENT" if days <= GST_URGENT_DAYS
                    else "UPCOMING" if days <= GST_UPCOMING_DAYS else "FUTURE",
        ))
    return GSTCalendar(events=tuple(events), next_due=events[0] if events else None)
