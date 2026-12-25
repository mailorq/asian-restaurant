"""the counters on a real redis: their atomicity is what the limits stand on"""

from concurrent.futures import ThreadPoolExecutor

import pytest
import redis

from llm import counters
from llm.counters import (
    Counter,
    CountersUnavailable,
    LimitReached,
    adjust,
    charge,
    pause,
    paused_for,
)


@pytest.fixture(autouse=True)
def _limits(limits):
    pass


@pytest.fixture
def store(settings):
    return redis.Redis.from_url(settings.REDIS_URL, decode_responses=True)


def test_parallel_calls_never_pass_the_limit(store):
    def attempt(_):
        try:
            charge(Counter("assistant:t:a", 7, 60))
            return True
        except LimitReached:
            return False

    with ThreadPoolExecutor(20) as pool:
        assert sum(pool.map(attempt, range(60))) == 7
    assert store.get("assistant:t:a") == "7"


def test_a_refusal_spends_nothing_and_names_the_longest_wait(store):
    charge(
        Counter("assistant:t:short", 1, 5),
        Counter("assistant:t:long", 1, 500),
        Counter("assistant:t:free", 9, 60),
    )
    with pytest.raises(LimitReached) as caught:
        charge(
            Counter("assistant:t:short", 1, 5),
            Counter("assistant:t:long", 1, 500),
            Counter("assistant:t:free", 9, 60),
        )
    assert 400 < caught.value.retry_after <= 500
    assert store.get("assistant:t:free") == "1"


def test_a_cost_above_the_rest_of_the_budget_is_refused(store):
    charge(Counter("assistant:t:tokens", 100, 60, cost=70))
    with pytest.raises(LimitReached):
        charge(Counter("assistant:t:tokens", 100, 60, cost=31))
    adjust("assistant:t:tokens", -50)
    charge(Counter("assistant:t:tokens", 100, 60, cost=80))
    assert store.get("assistant:t:tokens") == "100" and store.ttl("assistant:t:tokens") > 0


def test_a_correction_after_the_window_opens_no_new_one(store):
    adjust("assistant:t:gone", 500)
    assert store.exists("assistant:t:gone") == 0


def test_a_pause_ends_by_itself(store):
    assert paused_for("assistant:t:pause") == 0
    pause("assistant:t:pause", 30)
    assert 0 < paused_for("assistant:t:pause") <= 30


def test_without_a_store_nothing_is_let_through(settings):
    for url in ("", "redis://127.0.0.1:1/0"):
        settings.REDIS_URL = url
        counters._client.cache_clear()
        counters._script.cache_clear()
        for call in (
            lambda: charge(Counter("a", 1, 1)),
            lambda: adjust("a", 1),
            lambda: pause("a", 1),
            lambda: paused_for("a"),
        ):
            with pytest.raises(CountersUnavailable):
                call()
    counters._client.cache_clear()
    counters._script.cache_clear()
