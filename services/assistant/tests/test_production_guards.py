import runpy
from pathlib import Path

import pytest
from django.core.exceptions import ImproperlyConfigured

SETTINGS = str(Path(__file__).parent.parent / "config" / "settings.py")
GOOD = {
    "ASSISTANT_PRODUCTION": "1",
    "ASSISTANT_SECRET_KEY": "x" * 40,
    "ASSISTANT_ALLOWED_HOSTS": "assistant",
    "ASSISTANT_ENABLED": "1",
    "ASSISTANT_LLM": "gemini",
    "ASSISTANT_DATABASE_URL": "postgres://u:p@h/d",
}


def _load(monkeypatch, **changes):
    for name, value in {**GOOD, **changes}.items():
        monkeypatch.setenv(name, value)
    return runpy.run_path(SETTINGS)


def test_a_complete_configuration_starts(monkeypatch):
    assert _load(monkeypatch)["PRODUCTION"] is True


@pytest.mark.parametrize(
    "changes",
    [
        {"ASSISTANT_SECRET_KEY": "assistant-dev-insecure"},
        {"ASSISTANT_ALLOWED_HOSTS": "*"},
        {"ASSISTANT_DEBUG": "1"},
        {"ASSISTANT_LLM": "fake"},
        {"ASSISTANT_LLM": "openai"},
    ],
)
def test_an_unsafe_one_does_not(monkeypatch, changes):
    with pytest.raises(ImproperlyConfigured):
        _load(monkeypatch, **changes)
