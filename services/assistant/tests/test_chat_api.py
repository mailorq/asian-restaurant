import datetime as dt
import uuid

import pytest
from django.db import connection
from django.utils import timezone

from chat import auth, service
from chat.auth import Principal
from chat.models import Conversation, Exchange
from chat.retention import delete_old_conversations
from config import api
from llm import counters
from llm.base import ModelUnavailable
from llm.fake import FakeModel
from llm.limited import LimitedModel
from ordering.errand import Result
from retrieval import menu
from retrieval.indexing import index_knowledge
from retrieval.menu import Dish

pytestmark = pytest.mark.django_db

PEOPLE = {
    "anna": Principal("1", "customer", "customer", "a1"),
    "boris": Principal("2", "customer", "customer", "a2"),
    "guest": Principal("guest:x", "guest", "customer", "a3"),
    "operator": Principal("3", "operator", "staff", "a4"),
    "admin": Principal("4", "admin", "staff", "a5"),
}
MENU = [Dish(1, "dish", "Рамен", "сытный суп", 250.0, None, ("лапша",), ("глютен",), True, True)]


class Model(FakeModel):
    def __init__(self):
        self.calls = 0
        self.error = None

    def generate_json(self, request):
        self.calls += 1
        if self.error:
            raise self.error
        return super().generate_json(request)


@pytest.fixture(autouse=True)
def model(monkeypatch, settings, limits):
    settings.ENABLED = True
    settings.MIN_SIMILARITY = 0.15
    inner = Model()
    monkeypatch.setattr(api, "language_model", lambda: LimitedModel(inner))
    monkeypatch.setattr(auth, "principal_of", PEOPLE.get)
    monkeypatch.setattr(menu, "load_menu", lambda: MENU)
    return inner


@pytest.fixture
def ask(client):
    def ask(text="Привет", who="anna", conversation=None, message=None, extra=None, headers=None):
        body = {
            "conversation_id": str(conversation or uuid.uuid4()),
            "message_id": str(message or uuid.uuid4()),
            "message": text,
            **(extra or {}),
        }
        headers = {**(headers or {}), **({"Authorization": f"Bearer {who}"} if who else {})}
        return client.post(
            "/assistant-api/chat", body, content_type="application/json", headers=headers
        )

    return ask


def test_a_question_is_answered_from_the_knowledge_base(ask):
    index_knowledge(FakeModel())
    body = ask("Как отменить заказ?").json()
    assert body["status"] == "answered" and body["sources"]
    stored = Exchange.objects.get()
    assert (stored.answer, stored.model, stored.status) == (body["answer"], "fake", "answered")
    assert stored.chunk_ids and stored.input_tokens > 0


def test_a_dish_comes_with_the_card_of_the_storefront(ask):
    card = ask("Посоветуйте блюдо").json()["cards"][0]
    assert (card["name"], card["price"], card["allergens"]) == ("Рамен", 250.0, ["глютен"])


@pytest.mark.parametrize(
    ("who", "allowed"), [("admin", True), ("operator", False), ("anna", False)]
)
def test_admin_help_reaches_admins_only(ask, who, allowed):
    index_knowledge(FakeModel())
    body = ask("Как назначить роль сотрудника?", who=who).json()
    assert any("рол" in s["title"].lower() for s in body["sources"]) is allowed


def test_nobody_is_answered_without_a_token_or_with_the_assistant_off(ask, settings, model):
    assert ask(who=None).status_code == 401
    assert ask(who="stranger").status_code == 401
    settings.ENABLED = False
    assert ask().status_code == 404
    assert model.calls == 0 and not Conversation.objects.exists()


@pytest.mark.parametrize(
    "extra",
    [
        {"role": "admin"},
        {"message": "а" * 1001},
        {"message": " \x00 "},
        {"context": {"page": "x"}},
        {"context": {"product_id": 0}},
        {"conversation_id": "1"},
    ],
)
def test_a_malformed_message_is_refused(ask, extra, model):
    assert ask(extra=extra).status_code == 422
    assert model.calls == 0


def test_personal_data_is_neither_kept_nor_sent(ask, model, monkeypatch):
    sent = []
    original = FakeModel.generate_json
    monkeypatch.setattr(
        FakeModel,
        "generate_json",
        lambda self, request: sent.append(str(request)) or original(self, request),
    )
    ask("Привет, мой номер +380 50 123 45 67, почта a.b@mail.com")
    stored = Exchange.objects.get().question
    for text in (stored, *sent):
        assert "123 45 67" not in text and "mail.com" not in text
    assert stored == "Привет, мой номер [номер скрыт], почта [почта скрыта]"


def test_a_repeat_returns_the_stored_answer_and_costs_nothing(ask, model, settings):
    settings.LIMIT_USER_PER_MINUTE = 1
    ids = {"conversation": uuid.uuid4(), "message": uuid.uuid4()}
    first = ask(**ids)
    assert ask("другой текст", **ids).json() == first.json()
    assert model.calls == 1
    assert ask().status_code == 429


def test_a_conversation_belongs_to_whoever_opened_it(ask, model):
    ids = {"conversation": uuid.uuid4(), "message": uuid.uuid4()}
    ask(**ids)
    calls = model.calls
    assert ask(who="boris", **ids).status_code == 404
    assert ask(who="boris", conversation=ids["conversation"]).status_code == 404
    assert ask(message=ids["message"]).status_code == 404
    assert model.calls == calls and Exchange.objects.count() == 1


def test_a_conversation_does_not_cross_into_another_mode(ask, monkeypatch):
    conversation = uuid.uuid4()
    ask(who="admin", conversation=conversation)
    monkeypatch.setitem(PEOPLE, "admin", Principal("4", "admin", "customer", "a5"))
    assert ask(who="admin", conversation=conversation).status_code == 404


def test_a_message_being_answered_is_not_answered_twice(ask, model):
    ids = {"conversation": uuid.uuid4(), "message": uuid.uuid4()}
    ask(**ids)
    Exchange.objects.update(status="", reply={})
    refusal = ask(**ids)
    assert (refusal.status_code, refusal.json()["code"]) == (409, "in_progress")
    Exchange.objects.update(created_at=timezone.now() - service.IN_PROGRESS)
    assert ask(**ids).json()["status"] == "answered"


def test_an_outage_is_admitted_and_the_message_can_be_sent_again(ask, model):
    ids = {"conversation": uuid.uuid4(), "message": uuid.uuid4()}
    model.error = ModelUnavailable("503")
    refusal = ask(**ids)
    assert (refusal.status_code, refusal["Retry-After"]) == (503, "20")
    assert not Exchange.objects.exists()
    model.error = None
    counters._store().delete("assistant:provider:pause:fake")
    assert ask(**ids).status_code == 200


def test_the_limits_count_people_and_addresses_and_say_when_to_return(ask, settings, monkeypatch):
    settings.LIMIT_GUEST_PER_MINUTE, settings.LIMIT_ADDRESS_PER_MINUTE = 2, 3
    assert [ask(who="guest").status_code for _ in range(3)] == [200, 200, 429]
    # a guest who cleared the cookies is a new person at the same address
    monkeypatch.setitem(PEOPLE, "guest", Principal("guest:y", "guest", "customer", "a3"))
    assert [ask(who="guest").status_code for _ in range(2)] == [200, 429]
    assert 0 < int(ask(who="guest")["Retry-After"]) <= 60
    assert ask(who="anna").status_code == 200


def test_the_limit_of_the_provider_stops_everyone(ask, settings, model):
    settings.PROVIDER_PER_MINUTE = 1
    assert ask(who="anna").status_code == 200
    assert ask(who="boris").status_code == 429
    assert model.calls == 1


def test_without_counters_nobody_is_answered(ask, settings, model):
    settings.REDIS_URL = "redis://127.0.0.1:1/0"
    counters._client.cache_clear()
    counters._script.cache_clear()
    assert ask().status_code == 503
    counters._client.cache_clear()
    counters._script.cache_clear()
    assert model.calls == 0 and not Exchange.objects.exists()


@pytest.mark.django_db(transaction=True)
def test_no_database_connection_is_held_while_the_model_answers(ask, monkeypatch):
    held = []
    original = FakeModel.generate_json

    def generate(self, request):
        held.append(connection.connection is not None)
        return original(self, request)

    monkeypatch.setattr(FakeModel, "generate_json", generate)
    index_knowledge(FakeModel())
    assert ask("Как отменить заказ?").status_code == 200
    assert held == [False, False]


def test_old_conversations_go_with_their_messages(ask, settings):
    ask()
    old, kept = uuid.uuid4(), Conversation.objects.get().pk
    ask(conversation=old)
    Conversation.objects.filter(pk=old).update(
        last_message_at=timezone.now() - dt.timedelta(days=settings.CONVERSATION_DAYS, minutes=1)
    )
    assert delete_old_conversations() == 1
    assert list(Exchange.objects.values_list("conversation_id", flat=True)) == [kept]


def test_a_repeated_order_message_changes_the_cart_once(ask, monkeypatch, settings):
    settings.MCP_URL = "http://mcp/mcp"
    done = []

    def with_tools(token, work):
        done.append(token)
        return Result("Добавил.", cart_changed=True, changed=[1])

    monkeypatch.setattr(service, "with_tools", with_tools)
    ids = {"conversation": uuid.uuid4(), "message": uuid.uuid4()}
    # without the token of the storefront there is nobody's cart to change
    assert ask("Добавь рамен").json()["cart_changed"] is False
    signed = {"X-Orders-Token": "signed"}
    first = ask("Добавь рамен", headers=signed, **ids).json()
    assert first["cart_changed"] and first["draft"] is None
    assert ask("Добавь рамен", headers=signed, **ids).json() == first
    assert done == ["signed"]
    assert "signed" not in str(list(Exchange.objects.values()))
