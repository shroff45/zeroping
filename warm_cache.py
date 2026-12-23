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
from llm.prompts import SCHEMA_DASHBOARD, SCHEMA_EMAIL, dashboard_messages, email_messages


def warm(result, llm) -> dict[str, str]:
    """Generate and store each text. Returns {kind: outcome}."""
    jobs = {"dashboard": (dashboard_messages(result), SCHEMA_DASHBOARD)}
    for a in result.anomalies.anomalies:
        if a.severity == "ANOMALY":
            jobs[f"email_{a.client}"] = (email_messages(result, a.client), SCHEMA_EMAIL)

    allowed = build_allowlist(result)
    outcome = {}
    for kind, (messages, schema) in jobs.items():
        text = llm.generate(messages, schema=schema)
        if not text:
            outcome[kind] = "no answer from the model"
            continue
        ok, unknown = is_grounded(text, allowed)
        if not ok:
            outcome[kind] = f"rejected, unknown numbers: {unknown}"
            continue
        try:
            json.loads(text)
        except json.JSONDecodeError:
            outcome[kind] = "rejected, not valid JSON"
            continue
        stored = put(cache_key(result.snapshot_hash, kind), text)
        outcome[kind] = "stored" if stored else "could not be saved"
    return outcome


if __name__ == "__main__":
    model = OllamaBackend()
    if not model.health():
        sys.exit("Ollama is not running, or the model is not installed.")
    with get_session() as session:
        analysis = run_pipeline(load_snapshot(session))
    results = warm(analysis, model)
    for kind, status in results.items():
        print(f"{kind}: {status}")
    sys.exit(0 if all(s == "stored" for s in results.values()) else 1)
