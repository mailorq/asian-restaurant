import pytest
import redis

from llm import counters
from llm.base import EMBEDDING_DIMENSIONS
from retrieval.models import KnowledgeChunk


@pytest.fixture
def limits(settings):
    """unspent counters on the real store; only the keys of the assistant are removed from it"""
    # a test may point the settings at a dead store, and they are restored after this fixture is torn down
    url = settings.REDIS_URL

    def clear():
        store = redis.Redis.from_url(url)
        for key in store.scan_iter("assistant:*"):
            store.delete(key)
        store.close()

    counters._client.cache_clear()
    counters._script.cache_clear()
    clear()
    yield
    counters._client.cache_clear()
    counters._script.cache_clear()
    clear()


def axis(*weights: float) -> list[float]:
    """a vector whose first coordinates are given, so distances in a test can be read off the page"""
    return [*weights, *[0.0] * (EMBEDDING_DIMENSIONS - len(weights))]


@pytest.fixture
def make_chunk(db):
    def make(content, vector, audience="public", section="Раздел", model="m"):
        return KnowledgeChunk.objects.create(
            doc=f"d{KnowledgeChunk.objects.count()}",
            title="Документ",
            audience=audience,
            section=section,
            ordinal=0,
            content=content,
            digest="x",
            embedding=vector,
            embedding_model=model,
        )

    return make
