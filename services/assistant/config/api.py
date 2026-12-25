import logging
import uuid

from django.conf import settings
from ninja import NinjaAPI, Schema
from ninja.errors import HttpError
from pydantic import ConfigDict, Field, field_validator

from chat.auth import AssistantAuth, SigningKeysUnavailable
from chat.service import InProgress, NotYours, answer_message
from llm.base import ModelUnavailable
from llm.counters import CountersUnavailable, LimitReached
from llm.provider import language_model

logger = logging.getLogger("assistant.api")

MESSAGE_MAX = 1000

api = NinjaAPI(
    title="Assistant API",
    version="1.0.0",
    docs_url=None if settings.PRODUCTION else "/docs",
    openapi_url=None if settings.PRODUCTION else "/openapi.json",
    auth=AssistantAuth(),
)


def _refusal(request, status: int, code: str, detail: str, retry_after: int | None = None):
    response = api.create_response(request, {"code": code, "detail": detail}, status=status)
    if retry_after is not None:
        response["Retry-After"] = str(retry_after)
    return response


@api.exception_handler(LimitReached)
def limit_reached(request, exc: LimitReached):
    return _refusal(
        request, 429, "rate_limited", "Слишком много вопросов, попробуйте позже", exc.retry_after
    )


@api.exception_handler(ModelUnavailable)
@api.exception_handler(CountersUnavailable)
@api.exception_handler(SigningKeysUnavailable)
def unavailable(request, exc: Exception):
    logger.warning("cannot answer", extra={"reason": type(exc).__name__})
    return _refusal(request, 503, "unavailable", "Помощник временно недоступен", 20)


@api.exception_handler(NotYours)
def not_yours(request, exc: NotYours):
    return _refusal(request, 404, "unknown_conversation", "Разговор не найден, начните новый")


@api.exception_handler(InProgress)
def in_progress(request, exc: InProgress):
    return _refusal(request, 409, "in_progress", "Этот вопрос уже обрабатывается", 3)


class HealthOut(Schema):
    status: str


@api.get("/health", response=HealthOut, auth=None)
def health(request) -> dict:
    return {"status": "ok"}


class PageIn(Schema):
    model_config = ConfigDict(extra="forbid")

    product_id: int | None = Field(default=None, gt=0, lt=2**31)


class MessageIn(Schema):
    """the page names the conversation and the message, and nothing about who is asking"""

    model_config = ConfigDict(extra="forbid")

    conversation_id: uuid.UUID
    message_id: uuid.UUID
    message: str = Field(max_length=MESSAGE_MAX)
    context: PageIn = PageIn()

    @field_validator("message")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        value = value.replace("\x00", "").strip()
        if not value:
            raise ValueError("the message is empty")
        return value


class CardOut(Schema):
    product_id: int
    category: str
    name: str
    price: float
    image: str | None
    available: bool
    allergens: list[str]
    allergens_declared: bool
    reason: str


class SourceOut(Schema):
    title: str
    section: str


class DraftLineOut(Schema):
    product_id: int
    name: str
    quantity: int
    price: float


class DraftOut(Schema):
    draft_id: uuid.UUID
    items: list[DraftLineOut]
    total: float
    expires_at: str


class AnswerOut(Schema):
    message_id: uuid.UUID
    conversation_id: uuid.UUID
    status: str
    answer: str
    cards: list[CardOut]
    sources: list[SourceOut]
    notice: str
    draft: DraftOut | None
    cart_changed: bool


@api.post("/chat", response=AnswerOut)
def chat(request, data: MessageIn):
    if not settings.ENABLED:
        raise HttpError(404, "Not Found")
    return answer_message(
        language_model(),
        request.auth,
        conversation_id=data.conversation_id,
        message_id=data.message_id,
        text=data.message,
        product_id=data.context.product_id,
        # signed for the storefront's tools; it is handed on and never read here
        orders_token=request.headers.get("X-Orders-Token", ""),
    )
