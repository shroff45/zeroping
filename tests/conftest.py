"""The real app on the sample business, with no AI model running."""

import pytest

import core.db as db


@pytest.fixture
def app(tmp_path, monkeypatch):
    from pathlib import Path
    from streamlit.testing.v1 import AppTest
    import llm.cache as cache
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "ledgeai.db")
    monkeypatch.setattr(db, "_engine", None)
    monkeypatch.setattr(cache, "CACHE_DB", tmp_path / "cache.db")
    monkeypatch.setattr("llm.backend.OllamaBackend.health", lambda self: False)
    db.reset_to_golden()
    at = AppTest.from_file(str(Path(__file__).parent.parent / "app.py"), default_timeout=30).run()
    at.button(key="btn_analyse").click().run()
    yield at
    db._engine.dispose()
