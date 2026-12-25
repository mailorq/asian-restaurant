"""cuts the knowledge base into passages: one section of a document each, named by the document and the section"""

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path

AUDIENCES = ("public", "operator", "manager", "admin")
MAX_CHARS = 1500
_FIELDS = ("id", "audience", "title")


class KnowledgeError(ValueError):
    """a document the index cannot take; the index keeps what it had"""


@dataclass(frozen=True)
class Chunk:
    doc: str
    title: str
    audience: str
    section: str
    ordinal: int
    content: str

    @property
    def heading(self) -> str:
        return f"{self.title} > {self.section}"

    @property
    def digest(self) -> str:
        return hashlib.sha256(f"{self.heading}\n{self.content}".encode()).hexdigest()


def _front_matter(name: str, text: str) -> tuple[dict, str]:
    match = re.match(r"---\n(.*?)\n---\n", text, re.S)
    if not match:
        raise KnowledgeError(f"{name}: no front matter")
    fields = {}
    for line in match.group(1).splitlines():
        # the first colon only: a title may hold one of its own
        key, _, value = line.partition(":")
        fields[key.strip()] = value.strip()
    if sorted(fields) != sorted(_FIELDS) or not all(fields.values()):
        raise KnowledgeError(f"{name}: front matter needs {', '.join(_FIELDS)}")
    return fields, text[match.end() :]


def _split_long(text: str) -> list[str]:
    """splits by paragraphs, repeating the last one of a part in the next; a list or a paragraph is never cut"""
    if len(text) <= MAX_CHARS:
        return [text]
    parts: list[list[str]] = [[]]
    for paragraph in re.split(r"\n{2,}", text):
        current = parts[-1]
        if current and len("\n\n".join([*current, paragraph])) > MAX_CHARS:
            overlap = current[-1:] if len(current[-1]) + len(paragraph) <= MAX_CHARS else []
            parts.append([*overlap, paragraph])
        else:
            current.append(paragraph)
    return ["\n\n".join(p) for p in parts]


def chunk_document(name: str, text: str, audience: str) -> list[Chunk]:
    fields, body = _front_matter(name, text.replace("\r\n", "\n"))
    if fields["audience"] != audience or audience not in AUDIENCES:
        # the folder and the document must agree, so a moved file cannot change who reads it by accident
        raise KnowledgeError(f"{name}: audience {fields['audience']!r} in the folder {audience!r}")
    preamble, *sections = re.split(r"^## +(.+)$", body, flags=re.M)
    if preamble.strip():
        raise KnowledgeError(f"{name}: text before the first section belongs to no passage")
    chunks: list[Chunk] = []
    for title, content in zip(sections[::2], sections[1::2], strict=True):
        if not content.strip():
            raise KnowledgeError(f"{name}: the section {title!r} is empty")
        for part in _split_long(content.strip()):
            chunks.append(
                Chunk(fields["id"], fields["title"], audience, title.strip(), len(chunks), part)
            )
    if not chunks:
        raise KnowledgeError(f"{name}: no sections")
    return chunks


def load_knowledge(root: Path) -> list[Chunk]:
    chunks: list[Chunk] = []
    seen: dict[str, str] = {}
    for path in sorted(root.glob("*/*.md")):
        name = path.relative_to(root).as_posix()
        found = chunk_document(name, path.read_text(encoding="utf-8"), path.parent.name)
        doc = found[0].doc
        if doc in seen:
            raise KnowledgeError(f"{name}: the id {doc!r} is taken by {seen[doc]}")
        seen[doc] = name
        chunks += found
    if not chunks:
        raise KnowledgeError(f"no documents under {root}")
    return chunks
