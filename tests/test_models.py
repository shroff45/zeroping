"""Choosing the AI model."""

from types import SimpleNamespace

import pytest

from core.config import MODEL_ID
from llm import backend
from llm.cache import cache_key
from tests.test_recovery_screen import click
from ui import models

TAGS = [{"name": "big:26b", "size": 15.6e9}, {"name": MODEL_ID, "size": 6.1e9},
        {"name": "big:120b-cloud", "size": 400}, {"name": "far:1b", "size": 9, "remote_host": "https://x"},
        {"name": "nomic-embed-text:latest", "size": 3e8}]


@pytest.fixture
def tags(monkeypatch, tmp_path):
    monkeypatch.setattr(models, "CHOICE", tmp_path / "model.txt")
    monkeypatch.setattr(backend.requests, "get", lambda *a, **k: SimpleNamespace(
        status_code=200, raise_for_status=lambda: None, json=lambda: {"models": TAGS}))


def test_only_models_that_stay_on_this_computer_are_offered(tags):
    assert list(backend.OllamaBackend().installed()) == [MODEL_ID, "big:26b"]


def test_choice_is_used_and_remembered(app, tags):
    click(app, "btn_analyse")
    app.selectbox(key="ai_model").set_value("big:26b").run()
    assert not app.exception and models.chosen_model() == "big:26b"


def test_each_model_has_its_own_saved_answers():
    assert cache_key("h", "dashboard", "a") != cache_key("h", "dashboard", "b")
