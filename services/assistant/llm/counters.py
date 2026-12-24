"""counters over fixed windows, checked and charged in one step on one redis"""

import math
from dataclasses import dataclass
from functools import cache

import redis
from django.conf import settings
from redis.backoff import NoBackoff
from redis.retry import Retry

# every counter is checked before any is spent, so a refusal costs nothing; it returns the longest wait among the
# exhausted ones. ARGV holds a limit, a window in ms and a cost per key
_CHARGE = """
local wait = 0
for i, key in ipairs(KEYS) do
  local limit, window, cost = tonumber(ARGV[i * 3 - 2]), tonumber(ARGV[i * 3 - 1]), tonumber(ARGV[i * 3])
  if tonumber(redis.call('GET', key) or '0') + cost > limit then
    local ttl = redis.call('PTTL', key)
    if ttl < 0 then ttl = window end
    if ttl > wait then wait = ttl end
  end
end
if wait > 0 then return wait end
for i, key in ipairs(KEYS) do
  redis.call('INCRBY', key, tonumber(ARGV[i * 3]))
  if redis.call('PTTL', key) < 0 then
    redis.call('PEXPIRE', key, tonumber(ARGV[i * 3 - 1]))
  end
end
return 0
"""

# a window that ended meanwhile is left alone: a correction must not open a new one
_ADJUST = """
if redis.call('EXISTS', KEYS[1]) == 1 then
  redis.call('INCRBY', KEYS[1], tonumber(ARGV[1]))
end
return 0
"""

MINUTE = 60
DAY = 24 * 60 * 60


class LimitReached(Exception):
    def __init__(self, retry_after: int) -> None:
        super().__init__(f"retry after {retry_after}s")
        self.retry_after = retry_after


class CountersUnavailable(Exception):
    """the counters could not be read or written; the call is refused rather than let through uncounted"""


@dataclass(frozen=True)
class Counter:
    key: str
    limit: int
    window: int
    cost: int = 1


@cache
def _client() -> redis.Redis:
    # one attempt with a short timeout, so a stalled store answers 503 at once
    return redis.Redis.from_url(
        settings.REDIS_URL,
        socket_connect_timeout=0.25,
        socket_timeout=0.25,
        retry=Retry(NoBackoff(), 0),
    )


@cache
def _script():
    return _client().register_script(_CHARGE)


def _store() -> redis.Redis:
    if not settings.REDIS_URL:
        raise CountersUnavailable("ASSISTANT_REDIS_URL is not set")
    return _client()


def charge(*counters: Counter) -> None:
    _store()
    argv = [value for c in counters for value in (c.limit, c.window * 1000, c.cost)]
    try:
        wait_ms = _script()(keys=[c.key for c in counters], args=argv)
    except redis.RedisError as exc:
        raise CountersUnavailable(type(exc).__name__) from exc
    if wait_ms:
        raise LimitReached(math.ceil(wait_ms / 1000))


def adjust(key: str, amount: int) -> None:
    """corrects a counter charged by an estimate"""
    try:
        _store().eval(_ADJUST, 1, key, amount)
    except redis.RedisError as exc:
        raise CountersUnavailable(type(exc).__name__) from exc


def pause(key: str, seconds: int) -> None:
    try:
        _store().set(key, 1, ex=max(1, seconds))
    except redis.RedisError as exc:
        raise CountersUnavailable(type(exc).__name__) from exc


def paused_for(key: str) -> int:
    try:
        return max(0, int(_store().ttl(key)))
    except redis.RedisError as exc:
        raise CountersUnavailable(type(exc).__name__) from exc
