"""the cart and order tools as an mcp client meets them: over http, with a token of identity"""

import asyncio
import datetime as dt
import socket
import threading
import time
import uuid

import jwt as pyjwt
import pytest
import uvicorn
from django.contrib.auth import get_user_model
from mcp import Client
from mcp.client.oauth import BearerAuth

from accounts import jwt_service
from cart import service as cart_service
from mcp_server import tools
from mcp_server.asgi import application
from orders import service as order_service
from orders.models import Order, OrderDraft

pytestmark = pytest.mark.django_db(transaction=True)


def _serve(app):
    with socket.create_server(("127.0.0.1", 0)) as free:
        port = free.getsockname()[1]
    http = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    thread = threading.Thread(target=http.run, daemon=True)
    thread.start()
    while not http.started:
        time.sleep(0.02)
    return http, thread, f"http://127.0.0.1:{port}/mcp"


@pytest.fixture
def url(monkeypatch):
    monkeypatch.setattr(pyjwt.PyJWKClient, "fetch_data", lambda self: jwt_service.public_jwks())
    app = tools.server.streamable_http_app(stateless_http=True, json_response=True)
    http, thread, address = _serve(app)
    yield address
    http.should_exit = True
    thread.join(10)


def _with(url, token, work):
    async def run():
        async with Client(url, auth=BearerAuth(token), keep_open_on_network_error=True) as client:
            return await work(client)

    return asyncio.run(run())


@pytest.fixture
def call(url, user):
    def call(name, who=user, **arguments):
        token = jwt_service.issue_orders_token(who)
        return _with(url, token, lambda client: client.call_tool(name, arguments))

    return call


def _text(reply):
    assert reply.is_error, reply.structured_content
    return reply.content[0].text


def test_the_tools_cannot_place_or_cancel_an_order(url, user):
    listed = _with(url, jwt_service.issue_orders_token(user), lambda client: client.list_tools())
    assert {t.name for t in listed.tools} == {
        "search_menu",
        "get_product",
        "get_cart",
        "set_cart_item",
        "prepare_order",
        "get_order_status",
    }


def test_from_the_menu_to_a_prepared_order(call, user, make_product):
    soup = make_product(name="Том Ям", price="300.00", stock=5)
    make_product(name="Рамен")
    found = call("search_menu", query="том").structured_content["dishes"]
    assert [d["name"] for d in found] == ["Том Ям"]
    assert found[0]["allergens_declared"] is False
    cart = call("get_cart").structured_content
    change = call(
        "set_cart_item", product_id=soup.id, quantity=2, expected_version=cart["version"]
    ).structured_content
    assert change["applied"] and change["cart"]["total"] == 600
    draft = call("prepare_order").structured_content
    assert draft["total"] == 600 and draft["items"][0]["quantity"] == 2
    assert str(OrderDraft.objects.get(user=user).pk) == draft["draft_id"]
    assert not Order.objects.exists()


def test_a_write_with_an_old_version_changes_nothing(call, user, make_product, seed_cart):
    soup = make_product(stock=5)
    seed_cart(user.id, {soup.id: 1}, version=7)
    change = call("set_cart_item", product_id=soup.id, quantity=4, expected_version=6)
    assert change.structured_content["applied"] is False
    assert change.structured_content["cart"]["version"] == 7
    assert cart_service.read_sync(cart_service.user_key(user.id)).items == {soup.id: 1}


def test_a_customer_sees_only_their_own(call, user, make_product, seed_cart):
    soup = make_product(stock=9)
    seed_cart(user.id, {soup.id: 2})
    order = order_service.checkout(user, "ул. Пушкина, 12", "cash", "key-00000001")
    seed_cart(user.id, {soup.id: 3}, version=9)
    stranger = get_user_model().objects.create_user(username="stranger", password="Pass!2345")
    assert call("get_order_status").structured_content["order_id"] == order.pk
    assert "Такого заказа" in _text(call("get_order_status", who=stranger, order_id=order.pk))
    assert "пока нет" in _text(call("get_order_status", who=stranger))
    assert call("get_cart", who=stranger).structured_content["items"] == []


@pytest.mark.parametrize(
    "arguments",
    [
        {"product_id": 1, "quantity": 51, "expected_version": 0},
        {"product_id": 1, "quantity": -1, "expected_version": 0},
        {"product_id": 2**40, "quantity": 1, "expected_version": 0},
        {"product_id": "1 or 1=1", "quantity": 1, "expected_version": 0},
        {"product_id": 1, "quantity": 1},
    ],
)
def test_arguments_out_of_bounds_are_refused(call, user, arguments):
    assert call("set_cart_item", **arguments).is_error
    assert cart_service.read_sync(cart_service.user_key(user.id)).items == {}


def test_a_product_off_sale_is_not_found(call, make_product):
    hidden = make_product(name="Скрытый", is_active=False)
    assert "нет" in _text(call("get_product", product_id=hidden.id))
    assert "нет" in _text(
        call("set_cart_item", product_id=hidden.id, quantity=1, expected_version=0)
    )
    assert call("search_menu", query="скрытый").structured_content["dishes"] == []


def test_a_refusal_names_what_is_missing(call, user, make_product, seed_cart):
    soup = make_product(name="Том Ям", stock=1)
    seed_cart(user.id, {soup.id: 3})
    assert "Том Ям" in _text(call("prepare_order"))
    assert not OrderDraft.objects.exists()


def test_a_blocked_customer_is_refused_at_once(call, user, make_product):
    make_product()
    assert not call("search_menu").is_error
    get_user_model().objects.filter(pk=user.pk).update(is_active=False)
    assert "не действует" in _text(call("search_menu"))


def test_calls_are_limited_by_customer(call, user, monkeypatch):
    monkeypatch.setattr(tools, "CALLS_PER_MINUTE", 2)
    assert not call("get_cart").is_error and not call("get_cart").is_error
    assert "Слишком много" in _text(call("get_cart"))
    stranger = get_user_model().objects.create_user(username="stranger", password="Pass!2345")
    assert not call("get_cart", who=stranger).is_error


def test_calls_that_cannot_be_counted_are_refused(call, monkeypatch):
    def down(*args):
        raise ConnectionError

    monkeypatch.setattr("common.ratelimit._hit", down)
    assert "недоступен" in _text(call("get_cart"))


def _token(**changes):
    now = int(dt.datetime.now(dt.UTC).timestamp())
    claims = {"iss": "identity", "aud": "mcp", "sub": "1", "iat": now, "exp": now + 60, **changes}
    headers = {"kid": "dev-1"}
    return pyjwt.encode(claims, jwt_service._private_key(), algorithm="RS256", headers=headers)


def test_tokens_meant_for_others_open_nothing(url, user, employee_user, settings):
    settings.IDENTITY_JWT_KID = "dev-1"
    strangers = [
        jwt_service.issue_assistant_token(user, guest=None, mode="customer", address="a")[0],
        jwt_service.issue_employee_token(employee_user)[0],
        _token(iss="someone"),
        _token(exp=1),
        _token(aud="operations"),
        pyjwt.encode({"aud": "mcp", "sub": str(user.pk)}, "x" * 32, algorithm="HS256"),
        "nonsense",
    ]
    for token in strangers:
        with pytest.raises(BaseException) as refused:
            _with(url, token, lambda client: client.list_tools())
        assert not isinstance(refused.value, AssertionError)
    accepted = _with(url, _token(sub=str(user.pk)), lambda client: client.list_tools())
    assert accepted.tools


def test_a_request_under_a_foreign_host_name_is_refused(user, monkeypatch):
    monkeypatch.setattr(pyjwt.PyJWKClient, "fetch_data", lambda self: jwt_service.public_jwks())
    http, thread, address = _serve(application)
    try:
        with pytest.raises(BaseException):  # noqa: B017
            _with(address, jwt_service.issue_orders_token(user), lambda client: client.list_tools())
    finally:
        http.should_exit = True
        thread.join(10)


def test_a_crash_tells_the_client_nothing_of_itself(call, monkeypatch):
    secret = uuid.uuid4().hex

    def broken(user):
        raise RuntimeError(secret)

    monkeypatch.setattr("orders.drafts.prepare", broken)
    assert secret not in _text(call("prepare_order"))
