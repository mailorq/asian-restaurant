from functools import cache
from pathlib import Path

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured

from llm.base import LanguageModel
from llm.fake import FakeModel
from llm.gemini import GeminiModel
from llm.limited import LimitedModel


def _api_key() -> str:
    path = Path(settings.GEMINI_API_KEY_FILE) if settings.GEMINI_API_KEY_FILE else None
    if path is None or not path.is_file():
        raise ImproperlyConfigured(
            "ASSISTANT_GEMINI_API_KEY_FILE must point to a file with the api key"
        )
    key = path.read_text(encoding="utf-8-sig").strip()
    if not key:
        raise ImproperlyConfigured("the api key file is empty")
    # the http library quotes a header value it refuses, and that value would be the key
    if not (key.isascii() and key.isprintable()) or " " in key:
        raise ImproperlyConfigured("the api key file must hold the key alone, in one line")
    return key


@cache
def language_model() -> LanguageModel:
    if settings.LLM_PROVIDER == "fake":
        return LimitedModel(FakeModel())
    return LimitedModel(
        GeminiModel(
            api_key=_api_key(),
            base_url=settings.GEMINI_URL,
            model=settings.GEMINI_MODEL,
            embedding_model=settings.GEMINI_EMBEDDING_MODEL,
            timeout=settings.LLM_TIMEOUT_SECONDS,
        )
    )
