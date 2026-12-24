"""
the only way the service calls a provider: every call is counted before it leaves, across all processes

calls are limited per model and minute and per model and day, tokens per day over all models. tokens are charged by
the most the call can cost and corrected by what the provider reports; a call that ended without a report keeps the
full charge, since the provider may have billed it
"""

import json
import logging
import time

from django.conf import settings

from llm import counters
from llm.base import (
    EmbeddingReply,
    JsonReply,
    JsonRequest,
    LanguageModel,
    ModelError,
    ModelUnavailable,
    Passage,
    Usage,
)

logger = logging.getLogger("assistant.llm")

TOKENS_KEY = "assistant:provider:tokens:day"
# after the provider refuses or fails, nobody calls it for this long
PAUSE_SECONDS = 20
PAUSE_LIMIT_SECONDS = 300
RETRY_DELAY = 0.8


def _calls_key(model: str, window: str) -> str:
    return f"assistant:provider:calls:{window}:{model}"


def _pause_key(model: str) -> str:
    return f"assistant:provider:pause:{model}"


def _most_tokens(text: str) -> int:
    # a cyrillic letter is at most about one token and usually half of one; an estimate from above is what a budget needs
    return len(text)


def _settle(reserve: int, usage: Usage | None) -> None:
    if usage is not None:
        counters.adjust(TOKENS_KEY, usage.total - reserve)


class LimitedModel:
    def __init__(self, inner: LanguageModel) -> None:
        self._inner = inner
        self.name = inner.name
        self.embedding_name = inner.embedding_name

    def generate_json(self, request: JsonRequest) -> JsonReply:
        prompt = (
            request.system
            + "".join(t.text for t in request.turns)
            + json.dumps(request.schema, ensure_ascii=False)
        )
        reserve = _most_tokens(prompt) + request.max_output_tokens
        return self._call(self.name, reserve, lambda: self._inner.generate_json(request))

    def embed_query(self, text: str) -> EmbeddingReply:
        return self._call(
            self.embedding_name, _most_tokens(text), lambda: self._inner.embed_query(text)
        )

    def embed_passages(self, passages: list[Passage]) -> EmbeddingReply:
        reserve = sum(_most_tokens(p.title + p.text) for p in passages)
        return self._call(
            self.embedding_name, reserve, lambda: self._inner.embed_passages(passages)
        )

    def _call(self, model: str, reserve: int, call):
        try:
            return self._attempt(model, reserve, call)
        except ModelUnavailable as exc:
            if not exc.transient:
                self._pause(model, exc)
                raise
        time.sleep(RETRY_DELAY)
        try:
            return self._attempt(model, reserve, call)
        except ModelUnavailable as exc:
            self._pause(model, exc)
            raise

    @staticmethod
    def _attempt(model: str, reserve: int, call):
        waiting = counters.paused_for(_pause_key(model))
        if waiting:
            raise counters.LimitReached(waiting)
        counters.charge(
            counters.Counter(
                _calls_key(model, "minute"), settings.PROVIDER_PER_MINUTE, counters.MINUTE
            ),
            counters.Counter(_calls_key(model, "day"), settings.PROVIDER_PER_DAY, counters.DAY),
            counters.Counter(
                TOKENS_KEY, settings.PROVIDER_TOKENS_PER_DAY, counters.DAY, cost=reserve
            ),
        )
        try:
            reply = call()
        except ModelError as exc:
            _settle(reserve, exc.usage)
            raise
        _settle(reserve, reply.usage)
        return reply

    @staticmethod
    def _pause(model: str, exc: ModelUnavailable) -> None:
        seconds = min(exc.retry_after or PAUSE_SECONDS, PAUSE_LIMIT_SECONDS)
        counters.pause(_pause_key(model), seconds)
        logger.warning(
            "provider paused", extra={"model": model, "seconds": seconds, "reason": str(exc)}
        )
