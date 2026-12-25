import random

import pytest
from django.db import connection
from pgvector.django import CosineDistance

from llm.base import EMBEDDING_DIMENSIONS
from retrieval.models import DishVector, KnowledgeChunk
from retrieval.search import PASSAGES, find_passages, order_dishes
from tests.conftest import axis

pytestmark = pytest.mark.django_db


def _find(question="вопрос", vector=None, audiences=("public",), least=0.5):
    found = find_passages(
        question, vector or axis(1), audiences=audiences, model="m", min_similarity=least
    )
    return [f.content for f in found]


def test_a_passage_for_others_is_not_found_however_close_it_is(make_chunk):
    make_chunk("для всех", axis(1, 0.5))
    make_chunk("для администратора", axis(1), audience="admin")
    assert _find(audiences=("public",)) == ["для всех"]
    assert _find(audiences=("public", "admin")) == ["для администратора", "для всех"]


def test_common_words_do_not_make_a_distant_passage_an_answer(make_chunk):
    make_chunk("Заказ можно отменить до готовки", axis(0.1, 1))
    assert _find("как отменить заказ") == []


def test_a_passage_found_by_both_searches_comes_first(make_chunk):
    make_chunk("Оплата при получении", axis(1, 0.1))
    make_chunk("Отменить заказ можно до готовки", axis(1, 0.3))
    # the word form differs from the text: the russian configuration matches the stem
    assert _find("отмена заказов") == ["Отменить заказ можно до готовки", "Оплата при получении"]


@pytest.mark.parametrize(
    "question", ["", "!!!", "a & b | !c", "'); DROP TABLE x; --", "заказ:* <-> \\", "а" * 1000]
)
def test_any_text_is_a_safe_question(make_chunk, question):
    make_chunk("Текст", axis(1))
    assert _find(question) == ["Текст"]


def test_vectors_of_another_model_are_not_compared(make_chunk):
    make_chunk("старая модель", axis(1), model="other")
    assert _find() == []


def test_the_model_reads_a_few_passages_only(make_chunk):
    for n in range(PASSAGES + 3):
        make_chunk(f"фрагмент {n}", axis(1, n / 100))
    assert len(_find()) == PASSAGES


def test_dishes_are_ordered_and_an_unknown_one_goes_last():
    for pid, vector in ((1, axis(0.2, 1)), (2, axis(1)), (3, axis(1, 1))):
        DishVector.objects.create(product_id=pid, digest="x", embedding=vector, embedding_model="m")
    assert order_dishes([9, 1, 2], axis(1), model="m") == [2, 1, 9]


def test_the_vector_index_answers_the_query_and_agrees_with_the_exact_search():
    rng = random.Random(7)
    vectors = [[rng.gauss(0, 1) for _ in range(EMBEDDING_DIMENSIONS)] for _ in range(1500)]
    KnowledgeChunk.objects.bulk_create(
        KnowledgeChunk(
            doc="d",
            title="t",
            audience="public",
            section="s",
            ordinal=n,
            content="c",
            digest="x",
            embedding=v,
            embedding_model="m",
        )
        for n, v in enumerate(vectors)
    )
    with connection.cursor() as cursor:
        cursor.execute("ANALYZE retrieval_knowledgechunk")

    def nearest(target):
        return KnowledgeChunk.objects.order_by(CosineDistance("embedding", target)).values_list(
            "ordinal", flat=True
        )[:10]

    targets = [[a + rng.gauss(0, 0.5) for a in vectors[n]] for n in range(0, 1500, 75)]
    with connection.cursor() as cursor:
        cursor.execute("SET LOCAL enable_indexscan = off")
        exact = [set(nearest(t)) for t in targets]
        cursor.execute("SET LOCAL enable_indexscan = on")
        cursor.execute("SET LOCAL enable_seqscan = off")
        assert "chunk_embedding_hnsw" in nearest(targets[0]).explain()
        found = [set(nearest(t)) for t in targets]
    assert sum(len(a & b) for a, b in zip(exact, found, strict=True)) / (10 * len(targets)) > 0.8
    # the passage a question was made from is always among the first
    assert all(n in f for n, f in zip(range(0, 1500, 75), found, strict=True))
