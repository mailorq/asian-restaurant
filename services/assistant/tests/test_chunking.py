from pathlib import Path

import pytest

from retrieval.chunking import MAX_CHARS, KnowledgeError, chunk_document, load_knowledge

HEAD = "---\nid: orders\naudience: public\ntitle: Заказы: статусы\n---\n"


def _chunks(body, audience="public", head=HEAD):
    return chunk_document("orders.md", head + body, audience)


def test_a_section_becomes_a_passage_named_by_document_and_section():
    first, second = _chunks("\n## Статусы\n\nНовый.\n\n## Отмена\n\nДо готовки.\n")
    assert (first.heading, first.content, first.ordinal) == (
        "Заказы: статусы > Статусы",
        "Новый.",
        0,
    )
    assert (second.section, second.ordinal) == ("Отмена", 1)


def test_a_long_section_is_split_by_paragraphs_with_the_last_one_repeated():
    paragraphs = [f"{n} " + "а" * 600 for n in range(4)]
    chunks = _chunks("## Длинный\n\n" + "\n\n".join(paragraphs))
    assert all(len(c.content) <= MAX_CHARS for c in chunks)
    assert [c.content.split("\n\n") for c in chunks] == [
        paragraphs[0:2],
        paragraphs[1:3],
        paragraphs[2:4],
    ]


def test_the_digest_follows_the_heading_and_the_text():
    one = _chunks("## А\n\nтекст")[0]
    assert one.digest == _chunks("## А\r\n\r\nтекст\r\n")[0].digest
    assert one.digest != _chunks("## Б\n\nтекст")[0].digest


@pytest.mark.parametrize(
    ("head", "body", "audience"),
    [
        (HEAD, "## А\n\nтекст", "admin"),
        (HEAD.replace("public", "everyone"), "## А\n\nтекст", "everyone"),
        (HEAD.replace("title: Заказы: статусы\n", ""), "## А\n\nтекст", "public"),
        ("", "## А\n\nтекст", "public"),
        (HEAD, "вступление\n\n## А\n\nтекст", "public"),
        (HEAD, "## А\n\n## Б\n\nтекст", "public"),
        (HEAD, "", "public"),
    ],
)
def test_a_document_with_unclear_readers_or_structure_is_refused(head, body, audience):
    with pytest.raises(KnowledgeError):
        _chunks(body, audience, head)


def test_two_documents_cannot_share_an_id(tmp_path):
    (tmp_path / "public").mkdir()
    for name in ("a.md", "b.md"):
        (tmp_path / "public" / name).write_text(HEAD + "## А\n\nтекст", encoding="utf-8")
    with pytest.raises(KnowledgeError, match="taken by"):
        load_knowledge(tmp_path)


def test_the_knowledge_base_of_the_project_is_readable():
    chunks = load_knowledge(Path(__file__).parent.parent / "knowledge")
    assert {c.audience for c in chunks} == {"public", "operator", "manager", "admin"}
    assert all(len(c.content) <= MAX_CHARS for c in chunks)
