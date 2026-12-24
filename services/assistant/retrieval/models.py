from django.contrib.postgres.indexes import GinIndex
from django.contrib.postgres.search import SearchVector, SearchVectorField
from django.db import models
from pgvector.django import HnswIndex, VectorField

from llm.base import EMBEDDING_DIMENSIONS


class KnowledgeChunk(models.Model):
    doc = models.CharField(max_length=80)
    title = models.CharField(max_length=200)
    # who may read it; every search filters by it before anything reaches the model
    audience = models.CharField(max_length=16, db_index=True)
    section = models.CharField(max_length=200)
    ordinal = models.PositiveSmallIntegerField()
    content = models.TextField()
    digest = models.CharField(max_length=64)
    embedding = VectorField(dimensions=EMBEDDING_DIMENSIONS)
    # vectors of different models do not compare, so a search reads only those of the model it asks with
    embedding_model = models.CharField(max_length=80)
    words = models.GeneratedField(
        expression=SearchVector("title", "section", "content", config="russian"),
        output_field=SearchVectorField(),
        db_persist=True,
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["doc", "ordinal"], name="uniq_chunk_doc_ordinal")
        ]
        indexes = [
            HnswIndex(
                name="chunk_embedding_hnsw",
                fields=["embedding"],
                opclasses=["vector_cosine_ops"],
                m=16,
                ef_construction=64,
            ),
            GinIndex(name="chunk_words_gin", fields=["words"]),
        ]

    def __str__(self) -> str:
        return f"{self.doc}#{self.ordinal}"


class DishVector(models.Model):
    """where a dish stands in the search space; its price, stock and card are read from the storefront"""

    product_id = models.BigIntegerField(primary_key=True)
    digest = models.CharField(max_length=64)
    embedding = VectorField(dimensions=EMBEDDING_DIMENSIONS)
    embedding_model = models.CharField(max_length=80)
    synced_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [
            HnswIndex(
                name="dish_embedding_hnsw",
                fields=["embedding"],
                opclasses=["vector_cosine_ops"],
                m=16,
                ef_construction=64,
            ),
        ]

    def __str__(self) -> str:
        return f"dish {self.product_id}"
