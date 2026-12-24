# ui/refresh.py
# After the ledger changes: analyse again and stay on the same screen.

from __future__ import annotations

import streamlit as st

from core.db import get_session
from core.ledger import ImportResult
from core.pipeline import run_pipeline
from core.repository import load_snapshot
from llm.fallbacks import dashboard_fallback


def reanalyse(message: str) -> None:
    """
    Recalculate from the ledger, show `message`, and rerun the app.
    Uses the template summary, so the owner never waits for the AI after a
    small change. "Regenerate live" replaces it.
    """
    with get_session() as sess:
        result = run_pipeline(load_snapshot(sess))
    st.session_state.result = result
    summary = dashboard_fallback(result)
    st.session_state.narratives = {
        "dashboard": summary,
        "typed_headline": summary["headline"],   # skip the animation
        "notice": message,
    }
    st.rerun()


def show_import(what: str, done: ImportResult) -> None:
    """Report an import. Rows that were saved count even if others failed."""
    problems = " Not saved: " + "; ".join(done.errors) if done.errors else ""
    if done.added or done.settled or done.skipped:
        reanalyse(f"{what}: {done.summary()}{problems}")
    st.error(problems.strip() or "There was nothing to import.")
