"""what the rest of the service knows about a language model; the provider lives behind it"""

from dataclasses import dataclass
from typing import Literal, Protocol

EMBEDDING_DIMENSIONS = 768
# passages one embedding request may carry; one request is what the limits count
EMBEDDING_BATCH = 50

Task = Literal["plan", "how_to", "menu"]


@dataclass(frozen=True)
class Turn:
    author: Literal["user", "assistant"]
    text: str


@dataclass(frozen=True)
class Passage:
    title: str
    text: str


@dataclass(frozen=True)
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0

    def __add__(self, other: "Usage") -> "Usage":
        return Usage(
            self.input_tokens + other.input_tokens, self.output_tokens + other.output_tokens
        )

    @property
    def total(self) -> int:
        return self.input_tokens + self.output_tokens


@dataclass(frozen=True)
class JsonRequest:
    task: Task
    system: str
    turns: list[Turn]
    schema: dict
    max_output_tokens: int


# what the provider counted for a call; None when it did not say
NOTHING_SPENT = Usage()


@dataclass(frozen=True)
class JsonReply:
    data: dict
    usage: Usage | None = None


@dataclass(frozen=True)
class EmbeddingReply:
    vectors: list[list[float]]
    usage: Usage | None = None


class ModelError(Exception):
    """a call that gave no usable answer"""

    def __init__(self, message: str, usage: Usage | None = None) -> None:
        super().__init__(message)
        self.usage = usage


class ModelUnavailable(ModelError):
    """the provider did not answer or asked to wait; a transient failure is worth one more attempt"""

    def __init__(
        self,
        message: str,
        usage: Usage | None = None,
        *,
        retry_after: int | None = None,
        transient: bool = False,
    ) -> None:
        super().__init__(message, usage)
        self.retry_after = retry_after
        self.transient = transient


class ModelRefused(ModelError):
    """the provider's own filters withheld the answer"""


class BadModelReply(ModelError):
    """an answer that is not the json asked for"""


class LanguageModel(Protocol):
    name: str
    embedding_name: str

    def generate_json(self, request: JsonRequest) -> JsonReply: ...

    def embed_query(self, text: str) -> EmbeddingReply: ...

    def embed_passages(self, passages: list[Passage]) -> EmbeddingReply: ...
