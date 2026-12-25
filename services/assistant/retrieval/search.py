"""finds passages of the knowledge base and orders dishes by how close they are to a question"""

import re
from collections.abc import Iterable
from dataclasses import dataclass

from django.contrib.postgres.search import SearchQuery, SearchRank
from django.db.models import F
from pgvector.django import CosineDistance

from retrieval.models import DishVector, KnowledgeChunk

# how many each search brings to the fusion, how many passages the model reads, and the constant of reciprocal
# rank fusion that keeps one first place from outweighing agreement between the two searches
CANDIDATES = 20
PASSAGES = 5
RRF = 60


@dataclass(frozen=True)
class Found:
    id: int
    title: str
    section: str
    content: str
    similarity: float


def _any_word(text: str) -> SearchQuery | None:
    # a question rarely shares every word with its answer, so one word in common is enough to be ranked.
    # only word characters go in, which leaves nothing of the tsquery syntax to a visitor
    words = list(dict.fromkeys(re.findall(r"\w+", text)))[:30]
    return SearchQuery(" | ".join(words), config="russian", search_type="raw") if words else None


def find_passages(
    question: str,
    vector: list[float],
    *,
    audiences: Iterable[str],
    model: str,
    min_similarity: float,
) -> list[Found]:
    readable = KnowledgeChunk.objects.filter(audience__in=list(audiences), embedding_model=model)
    measured = readable.annotate(distance=CosineDistance("embedding", vector))
    by_meaning = list(measured.order_by("distance")[:CANDIDATES])
    words = _any_word(question)
    by_words = (
        []
        if words is None
        else list(
            measured.filter(words=words)
            .annotate(rank=SearchRank(F("words"), words))
            .order_by("-rank", "id")[:CANDIDATES]
        )
    )
    score: dict[int, float] = {}
    chunks = {}
    for found in (by_meaning, by_words):
        for place, chunk in enumerate(found, start=1):
            chunks[chunk.id] = chunk
            score[chunk.id] = score.get(chunk.id, 0.0) + 1 / (RRF + place)
    # shared words alone do not make a passage an answer: it also has to be about the same thing
    near = [c for c in chunks.values() if 1 - c.distance >= min_similarity]
    near.sort(key=lambda c: (-score[c.id], c.id))
    return [Found(c.id, c.title, c.section, c.content, 1 - c.distance) for c in near[:PASSAGES]]


def order_dishes(product_ids: list[int], vector: list[float], *, model: str) -> list[int]:
    """the given dishes, nearest first; one the index does not know yet goes last instead of disappearing"""
    known = list(
        DishVector.objects.filter(product_id__in=product_ids, embedding_model=model)
        .order_by(CosineDistance("embedding", vector))
        .values_list("product_id", flat=True)
    )
    seen = set(known)
    return known + [pid for pid in product_ids if pid not in seen]
