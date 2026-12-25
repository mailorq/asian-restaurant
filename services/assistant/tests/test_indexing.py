import pytest

from llm.base import EmbeddingReply, ModelUnavailable
from llm.fake import FakeModel
from retrieval.chunking import KnowledgeError
from retrieval.indexing import index_knowledge, index_menu
from retrieval.menu import Dish
from retrieval.models import DishVector, KnowledgeChunk

pytestmark = pytest.mark.django_db


class Counting(FakeModel):
    def __init__(self, name="fake-embedding"):
        self.embedding_name = name
        self.embedded = []

    def embed_passages(self, passages):
        self.embedded.append([p.title for p in passages])
        return super().embed_passages(passages)


@pytest.fixture
def base(tmp_path):
    def write(audience, doc, **sections):
        folder = tmp_path / audience
        folder.mkdir(exist_ok=True)
        body = "\n".join(f"## {title}\n\n{text}\n" for title, text in sections.items())
        (folder / f"{doc}.md").write_text(
            f"---\nid: {doc}\naudience: {audience}\ntitle: {doc}\n---\n{body}", encoding="utf-8"
        )

    write.root = tmp_path
    return write


def test_only_what_changed_is_sent_to_the_model(base):
    base("public", "orders", А="один", Б="два")
    model = Counting()
    assert index_knowledge(model, base.root) == 2
    assert index_knowledge(model, base.root) == 0
    base("public", "orders", А="один", Б="два и еще", В="три")
    assert index_knowledge(model, base.root) == 2
    assert model.embedded == [["orders > А", "orders > Б"], ["orders > Б", "orders > В"]]
    assert list(KnowledgeChunk.objects.order_by("ordinal").values_list("content", flat=True)) == [
        "один",
        "два и еще",
        "три",
    ]


def test_a_document_moved_to_other_readers_moves_in_the_index(base):
    base("public", "roles", А="один")
    model = Counting()
    index_knowledge(model, base.root)
    (base.root / "public" / "roles.md").unlink()
    base("admin", "roles", А="один")
    assert index_knowledge(model, base.root) == 0
    assert list(KnowledgeChunk.objects.values_list("audience", flat=True)) == ["admin"]


def test_another_embedding_model_rebuilds_the_index(base):
    base("public", "orders", А="один")
    index_knowledge(Counting("old"), base.root)
    assert index_knowledge(Counting("new"), base.root) == 1
    assert list(KnowledgeChunk.objects.values_list("embedding_model", flat=True)) == ["new"]


def test_a_failure_leaves_the_index_as_it_was(base):
    base("public", "orders", А="один")
    index_knowledge(Counting(), base.root)

    class Away(Counting):
        def embed_passages(self, passages):
            raise ModelUnavailable("503")

    base("public", "orders", А="один", Б="два")
    with pytest.raises(ModelUnavailable):
        index_knowledge(Away(), base.root)
    (base.root / "public" / "broken.md").write_text("без шапки", encoding="utf-8")
    with pytest.raises(KnowledgeError):
        index_knowledge(Counting(), base.root)
    assert list(KnowledgeChunk.objects.values_list("content", flat=True)) == ["один"]


def _dish(pid, name, price=100.0, available=True):
    return Dish(pid, "dish", name, "описание", price, None, ("рис",), (), True, available)


def test_the_menu_index_follows_the_text_and_not_the_price():
    model = Counting()
    assert index_menu(model, [_dish(1, "Рис"), _dish(2, "Удон")]) == 2
    assert (
        index_menu(model, [_dish(1, "Рис", price=999, available=False), _dish(2, "Удон курица")])
        == 1
    )
    assert index_menu(model, [_dish(2, "Удон курица")]) == 0
    assert list(DishVector.objects.values_list("product_id", flat=True)) == [2]


def test_a_reply_with_fewer_vectors_changes_nothing(base):
    class Short(Counting):
        def embed_passages(self, passages):
            return EmbeddingReply(super().embed_passages(passages).vectors[:-1])

    base("public", "orders", А="один", Б="два")
    with pytest.raises(ValueError):
        index_knowledge(Short(), base.root)
    assert not KnowledgeChunk.objects.exists()
