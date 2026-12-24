"""
Prepare the AI text for the current ledger, so the app can show it instantly.

Run with Ollama running:  python warm_cache.py
Text that fails the number check is not stored; the app then uses its template.
"""

import json
import sys

from core.db import get_session
from core.pipeline import run_pipeline
from core.repository import load_snapshot
from llm.backend import OllamaBackend
from llm.cache import cache_key, put
from llm.grounding import build_allowlist, is_grounded
from llm.message_check import summary_problems
from llm.prompts import SCHEMA_DASHBOARD, dashboard_messages


def warm(result, llm) -> str:
    """Write and store the dashboard summary. Returns the outcome."""
    text = llm.generate(dashboard_messages(result), schema=SCHEMA_DASHBOARD)
    if not text:
        return "no answer from the model"
    ok, unknown = is_grounded(text, build_allowlist(result))
    if not ok:
        return f"rejected, unknown numbers: {unknown}"
    try:
        problems = summary_problems(json.loads(text), result)
    except json.JSONDecodeError:
        return "rejected, not valid JSON"
    if problems:
        return f"rejected: {problems}"
    return "stored" if put(cache_key(result.snapshot_hash, "dashboard"), text) else "could not be saved"


if __name__ == "__main__":
    model = OllamaBackend()
    if not model.health():
        sys.exit("Ollama is not running, or the model is not installed.")
    with get_session() as session:
        analysis = run_pipeline(load_snapshot(session))
    outcome = warm(analysis, model)
    print(f"Dashboard summary: {outcome}")
    sys.exit(0 if outcome == "stored" else 1)
