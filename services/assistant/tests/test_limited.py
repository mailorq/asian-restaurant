"""every call to a provider is counted, and what the counters refuse never reaches it"""

import pytest

from llm import counters, limited
from llm.base import (
    NOTHING_SPENT,
    EmbeddingReply,
    JsonReply,
    JsonRequest,
    ModelRefused,
    ModelUnavailable,
    Turn,
    Usage,
)
from llm.limited import TOKENS_KEY, LimitedModel

REQUEST = JsonRequest("plan", "s" * 10, [Turn("user", "u" * 20)], {}, 100)
RESERVED = 10 + 20 + 2 + 100


class Provider:
    name = "small"
    embedding_name = "vectors"

    def __init__(self, *outcomes):
        self.outcomes = list(outcomes)
        self.calls = 0

    def generate_json(self, request):
        self.calls += 1
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    def embed_query(self, text):
        self.calls += 1
        return EmbeddingReply([[0.0]])


@pytest.fixture(autouse=True)
def store(monkeypatch, settings):
    """the counters of llm.counters kept in a dict; the real ones are tested on redis"""
    settings.PROVIDER_PER_MINUTE, settings.PROVIDER_PER_DAY = 5, 10
    settings.PROVIDER_TOKENS_PER_DAY = 1000
    spent, pauses = {}, {}

    def charge(*asked):
        if any(spent.get(c.key, 0) + c.cost > c.limit for c in asked):
            raise counters.LimitReached(30)
        for c in asked:
            spent[c.key] = spent.get(c.key, 0) + c.cost

    monkeypatch.setattr(counters, "charge", charge)
    monkeypatch.setattr(
        counters, "adjust", lambda key, amount: spent.update({key: spent[key] + amount})
    )
    monkeypatch.setattr(counters, "pause", pauses.__setitem__)
    monkeypatch.setattr(counters, "paused_for", lambda key: pauses.get(key, 0))
    monkeypatch.setattr(limited, "RETRY_DELAY", 0)
    spent["pauses"] = 0
    return spent


def _calls(store):
    return store.get("assistant:provider:calls:minute:small", 0)


def test_tokens_are_reserved_and_corrected_by_the_report(store):
    LimitedModel(Provider(JsonReply({}, Usage(30, 12)))).generate_json(REQUEST)
    assert (_calls(store), store[TOKENS_KEY]) == (1, 42)


def test_a_call_without_a_report_keeps_the_whole_reserve(store):
    LimitedModel(Provider(JsonReply({}))).generate_json(REQUEST)
    assert store[TOKENS_KEY] == RESERVED


def test_the_limit_of_calls_stops_the_next_one(store):
    provider = Provider(*[JsonReply({}, Usage(1, 1))] * 6)
    model = LimitedModel(provider)
    for _ in range(5):
        model.generate_json(REQUEST)
    with pytest.raises(counters.LimitReached):
        model.generate_json(REQUEST)
    assert provider.calls == 5


def test_the_token_budget_stops_a_call_that_could_overrun_it(store, settings):
    settings.PROVIDER_TOKENS_PER_DAY = RESERVED - 1
    provider = Provider(JsonReply({}))
    with pytest.raises(counters.LimitReached):
        LimitedModel(provider).generate_json(REQUEST)
    assert provider.calls == 0


def test_a_repeat_after_an_outage_is_counted_as_a_call(store):
    provider = Provider(ModelUnavailable("503", transient=True), JsonReply({}, Usage(1, 1)))
    LimitedModel(provider).generate_json(REQUEST)
    assert (provider.calls, _calls(store)) == (2, 2)
    assert store[TOKENS_KEY] == RESERVED + 2


def test_a_quota_refusal_is_not_repeated_and_pauses_everyone(store):
    provider = Provider(ModelUnavailable("429", NOTHING_SPENT, retry_after=40), JsonReply({}))
    model = LimitedModel(provider)
    with pytest.raises(ModelUnavailable):
        model.generate_json(REQUEST)
    with pytest.raises(counters.LimitReached) as caught:
        model.generate_json(REQUEST)
    assert (provider.calls, caught.value.retry_after, store[TOKENS_KEY]) == (1, 40, 0)
    # the pause is per model: vectors have a quota of their own
    model.embed_query("вопрос")


def test_a_refused_answer_is_paid_for(store):
    with pytest.raises(ModelRefused):
        LimitedModel(Provider(ModelRefused("SAFETY", Usage(20, 1)))).generate_json(REQUEST)
    assert store[TOKENS_KEY] == 21


def test_unreadable_counters_refuse_the_call(monkeypatch):
    def broken(*asked):
        raise counters.CountersUnavailable

    monkeypatch.setattr(counters, "charge", broken)
    provider = Provider(JsonReply({}))
    with pytest.raises(counters.CountersUnavailable):
        LimitedModel(provider).generate_json(REQUEST)
    assert provider.calls == 0
