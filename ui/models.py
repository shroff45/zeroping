# ui/models.py
# Choose which AI model on this computer answers. Nothing here uses the cloud.

from __future__ import annotations

from pathlib import Path

import streamlit as st

from core.config import MODEL_ID
from llm.backend import OllamaBackend

CHOICE = Path("data/ai_model.txt")      # remembered between visits
# Name, download size in GB (Ollama library, December 2026), and who it suits
STRONGER = (
    ("gemma4:12b-it-qat", 7.2, "a computer with 16 GB of memory or more"),
    ("gemma4:26b-a4b-it-qat", 15.6, "a workstation with 32 GB of memory or more"),
)


def chosen_model() -> str:
    try:
        return CHOICE.read_text(encoding="utf-8").strip() or MODEL_ID
    except OSError:
        return MODEL_ID


def _save() -> None:
    CHOICE.write_text(st.session_state.ai_model, encoding="utf-8")


def render_model_choice(llm: OllamaBackend) -> None:
    st.markdown("### 🧠 AI model")
    st.caption("A stronger model can write and reason better, but it is slower and needs more memory. "
               "The money figures stay the same, because fixed formulas work them out. "
               "Every model runs on this computer.")
    installed = llm.installed()
    if not installed:
        st.info("Ollama is not running, or it has no models yet. Start it, then reload this page.")
    else:
        names = list(installed)
        st.selectbox(
            "Model", names, index=names.index(llm.model) if llm.model in names else None,
            placeholder=f"{llm.model} is not installed. Choose another.",
            key="ai_model", on_change=_save,
            format_func=lambda n: f"{n} ({installed[n]:.1f} GB)" + (", standard" if n == MODEL_ID else ""),
        )
    missing = [m for m in STRONGER if m[0] not in installed]
    if missing:
        with st.expander("Add a stronger model"):
            st.markdown("Run one of these in a terminal, then reload this page. The memory advice is a rough guide.")
            for name, size, suits in missing:
                st.markdown(f"For {suits} ({size:g} GB download):")
                st.code(f"ollama pull {name}", language=None)
