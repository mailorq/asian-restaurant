"""keeps the index equal to the knowledge base and to the menu, asking for vectors only of what changed"""

import hashlib
import logging
from pathlib import Path

from django.conf import settings
from django.db import transaction

from config.db import release_connection
from llm.base import EMBEDDING_BATCH, LanguageModel, Passage
from retrieval.chunking import Chunk, load_knowledge
from retrieval.menu import Dish
from retrieval.models import DishVector, KnowledgeChunk

logger = logging.getLogger("assistant.index")

KNOWLEDGE = Path(settings.BASE_DIR) / "knowledge"


def _embed(model: LanguageModel, passages: list[Passage]) -> list[list[float]]:
    release_connection()
    vectors: list[list[float]] = []
    for start in range(0, len(passages), EMBEDDING_BATCH):
        vectors += model.embed_passages(passages[start : start + EMBEDDING_BATCH]).vectors
    return vectors


def index_knowledge(model: LanguageModel, root: Path = KNOWLEDGE) -> int:
    chunks = load_knowledge(root)
    indexed = set(
        KnowledgeChunk.objects.values_list(
            "doc", "ordinal", "audience", "digest", "embedding_model"
        )
    )
    if indexed == {(c.doc, c.ordinal, c.audience, c.digest, model.embedding_name) for c in chunks}:
        return 0
    # a digest covers the heading and the text, all a vector is made of
    vector_of = dict(
        KnowledgeChunk.objects.filter(embedding_model=model.embedding_name).values_list(
            "digest", "embedding"
        )
    )
    fresh = [c for c in chunks if c.digest not in vector_of]
    vectors = _embed(model, [Passage(c.heading, c.content) for c in fresh])
    vector_of.update({c.digest: v for c, v in zip(fresh, vectors, strict=True)})
    # replaced in one step: a search sees the previous knowledge base or the new one, never a half of each
    with transaction.atomic():
        KnowledgeChunk.objects.all().delete()
        KnowledgeChunk.objects.bulk_create(_row(c, vector_of[c.digest], model) for c in chunks)
    logger.info("knowledge indexed", extra={"chunks": len(chunks), "embedded": len(fresh)})
    return len(fresh)


def _row(chunk: Chunk, vector, model: LanguageModel) -> KnowledgeChunk:
    return KnowledgeChunk(
        doc=chunk.doc,
        title=chunk.title,
        audience=chunk.audience,
        section=chunk.section,
        ordinal=chunk.ordinal,
        content=chunk.content,
        digest=chunk.digest,
        embedding=vector,
        embedding_model=model.embedding_name,
    )


def _dish_text(dish: Dish) -> str:
    return f"{dish.description} Состав: {', '.join(dish.ingredients)}."


def index_menu(model: LanguageModel, dishes: list[Dish]) -> int:
    texts = {d.id: Passage(d.name, _dish_text(d)) for d in dishes}
    digests = {
        pid: hashlib.sha256(f"{p.title}\n{p.text}".encode()).hexdigest() for pid, p in texts.items()
    }
    known = dict(
        DishVector.objects.filter(embedding_model=model.embedding_name).values_list(
            "product_id", "digest"
        )
    )
    changed = [pid for pid, digest in digests.items() if known.get(pid) != digest]
    vectors = _embed(model, [texts[pid] for pid in changed]) if changed else []
    with transaction.atomic():
        DishVector.objects.exclude(product_id__in=list(texts)).delete()
        DishVector.objects.bulk_create(
            [
                DishVector(
                    product_id=pid,
                    digest=digests[pid],
                    embedding=vector,
                    embedding_model=model.embedding_name,
                )
                for pid, vector in zip(changed, vectors, strict=True)
            ],
            update_conflicts=True,
            unique_fields=["product_id"],
            update_fields=["digest", "embedding", "embedding_model", "synced_at"],
        )
    if changed:
        logger.info("menu indexed", extra={"dishes": len(texts), "embedded": len(changed)})
    return len(changed)
