"""a chat message from the page to the stored answer: whose conversation it is, whether it is a repeat, what is kept"""

import datetime as dt
import time
import uuid

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone

from chat import prompts
from chat.assistant import Assistant, Reply, RunErrand
from chat.auth import Principal
from chat.guard import mask_personal
from chat.limits import charge_message
from chat.models import Conversation, Exchange
from config.db import release_connection
from llm.base import EmbeddingReply, JsonReply, JsonRequest, LanguageModel, Passage, Turn
from ordering.client import with_tools
from retrieval import menu, search

# how much of a conversation the model is reminded of, and how long an unanswered message counts as being answered
HISTORY = 3
IN_PROGRESS = dt.timedelta(seconds=90)


class NotYours(Exception):
    """the conversation or the message belongs to someone else"""


class InProgress(Exception):
    """the same message is being answered by another request"""


class _OffDatabase:
    """a model whose calls never hold a database connection: they last seconds, and the pool is a few connections"""

    def __init__(self, inner: LanguageModel) -> None:
        self._inner = inner
        self.name = inner.name
        self.embedding_name = inner.embedding_name

    def generate_json(self, request: JsonRequest) -> JsonReply:
        release_connection()
        return self._inner.generate_json(request)

    def embed_query(self, text: str) -> EmbeddingReply:
        release_connection()
        return self._inner.embed_query(text)

    def embed_passages(self, passages: list[Passage]) -> EmbeddingReply:
        release_connection()
        return self._inner.embed_passages(passages)


def _public(exchange_id: uuid.UUID, conversation_id: uuid.UUID, reply: Reply) -> dict:
    return {
        "message_id": str(exchange_id),
        "conversation_id": str(conversation_id),
        "status": reply.status,
        "answer": reply.answer,
        "cards": reply.cards,
        "sources": reply.sources,
        "notice": reply.notice,
        "draft": reply.draft,
        "cart_changed": reply.cart_changed,
    }


def _answered(
    principal: Principal, message_id: uuid.UUID, conversation_id: uuid.UUID
) -> dict | None:
    """the stored answer of a repeated message, None when the message is new or was abandoned"""
    exchange = Exchange.objects.select_related("conversation").filter(pk=message_id).first()
    if exchange is None:
        return None
    if (
        exchange.conversation.subject != principal.subject
        or exchange.conversation_id != conversation_id
    ):
        raise NotYours
    if exchange.status:
        return exchange.reply
    if timezone.now() - exchange.created_at < IN_PROGRESS:
        raise InProgress
    exchange.delete()
    return None


def _open(
    principal: Principal, conversation_id: uuid.UUID, message_id: uuid.UUID, question: str
) -> list[Turn]:
    now = timezone.now()
    try:
        with transaction.atomic():
            conversation, _ = Conversation.objects.get_or_create(
                pk=conversation_id,
                defaults={
                    "subject": principal.subject,
                    "mode": principal.mode,
                    "last_message_at": now,
                },
            )
            if (conversation.subject, conversation.mode) != (principal.subject, principal.mode):
                raise NotYours
            recent = list(
                conversation.exchanges.exclude(status="")
                .order_by("-created_at")
                .values_list("question", "answer")[:HISTORY]
            )
            Exchange.objects.create(
                id=message_id, conversation=conversation, question=question, created_at=now
            )
            Conversation.objects.filter(pk=conversation.pk).update(last_message_at=now)
    except IntegrityError as exc:
        # the same message sent twice at once: the other request took it
        raise InProgress from exc
    return [turn for q, a in reversed(recent) for turn in (Turn("user", q), Turn("assistant", a))]


def _errands(token: str) -> RunErrand | None:
    if not (settings.MCP_URL and token):
        return None

    def run(work):
        # several calls over the network, and none of them needs this database
        release_connection()
        return with_tools(token, work)

    return run


def answer_message(
    model: LanguageModel,
    principal: Principal,
    *,
    conversation_id: uuid.UUID,
    message_id: uuid.UUID,
    text: str,
    product_id: int | None = None,
    orders_token: str = "",
) -> dict:
    repeated = _answered(principal, message_id, conversation_id)
    if repeated is not None:
        return repeated
    # a repeat is answered above and costs nothing
    charge_message(principal)
    question = mask_personal(text)
    history = _open(principal, conversation_id, message_id, question)
    started = time.monotonic()
    assistant = Assistant(
        _OffDatabase(model),
        load_menu=menu.load_menu,
        find_passages=search.find_passages,
        order_dishes=search.order_dishes,
        run_errand=_errands(orders_token),
    )
    try:
        reply = assistant.reply(principal, question, history, product_id)
    except Exception:
        # the message can be sent again under the same id
        Exchange.objects.filter(pk=message_id, status="").delete()
        raise
    public = _public(message_id, conversation_id, reply)
    Exchange.objects.filter(pk=message_id).update(
        status=reply.status,
        answer=reply.answer,
        reply=public,
        chunk_ids=reply.chunk_ids,
        model=model.name,
        prompt_version=prompts.VERSION,
        input_tokens=reply.usage.input_tokens,
        output_tokens=reply.usage.output_tokens,
        latency_ms=int((time.monotonic() - started) * 1000),
    )
    return public
