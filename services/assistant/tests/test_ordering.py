"""an errand over a cart kept in memory, and the client itself over the real protocol"""

import asyncio
import socket
import threading
import time

import pytest
import uvicorn
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.provider import AccessToken
from mcp.server.auth.settings import AuthSettings
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings

from ordering import client, errand, phrases
from ordering.client import Cart, CartChange, Draft, OrderingUnavailable, OrderState, ToolRefused
from ordering.errand import Wanted

NAMES = {1: "Рамен", 3: "Том Ям"}


class Store:
    """the storefront's cart: versions, stock and a neighbour who may change it in between"""

    def __init__(self, items=None, stock=50, meddling=0):
        self.items, self.version, self.stock = dict(items or {}), 4, stock
        self.meddling = meddling
        self.fail_on = None
        self.calls = []

    def _cart(self):
        lines = [
            {"product_id": p, "name": NAMES[p], "quantity": q, "price": 100.0}
            for p, q in self.items.items()
        ]
        return Cart(
            version=self.version,
            items=lines,
            total=100.0 * sum(self.items.values()),
            limited_by_stock=[],
        )

    def _called(self, name):
        self.calls.append(name)
        if self.fail_on and len(self.calls) >= self.fail_on[0]:
            raise self.fail_on[1]

    async def cart(self):
        self._called("cart")
        return self._cart()

    async def set_item(self, product_id, quantity, version):
        self._called(f"set {product_id}={quantity}")
        if self.meddling:
            self.meddling -= 1
            self.items[product_id] = self.items.get(product_id, 0) + 1
            self.version += 1
        if version != self.version:
            return CartChange(applied=False, cart=self._cart())
        self.items[product_id] = min(quantity, self.stock)
        self.items = {p: q for p, q in self.items.items() if q}
        self.version += 1
        return CartChange(applied=True, cart=self._cart())

    async def prepare(self):
        self._called("prepare")
        if not self.items:
            raise ToolRefused("Корзина пуста")
        cart = self._cart()
        return Draft(draft_id="d", items=cart.items, total=cart.total, expires_at="t")

    async def last_order(self):
        self._called("status")
        return OrderState(order_id=12, status_name="Готовится", total=250.5)


def _run(store, *wanted, step="cart"):
    lines = [Wanted(p, NAMES[p], action, quantity) for p, action, quantity in wanted]
    return asyncio.run(errand.run(store, lines, step))


@pytest.mark.parametrize(
    ("before", "line", "after"),
    [
        ({}, (3, "add", 2), {3: 2}),
        ({3: 1}, (3, "add", 2), {3: 3}),
        ({3: 5}, (3, "set", 2), {3: 2}),
        ({3: 5}, (3, "remove", 1), {}),
        ({3: 3}, (3, "less", 1), {3: 2}),
        ({3: 1}, (3, "less", 2), {}),
    ],
)
def test_the_cart_ends_as_it_was_asked(before, line, after):
    store = Store(before)
    result = _run(store, line)
    assert store.items == after
    assert result.done and result.cart_changed and result.draft is None


@pytest.mark.parametrize("line", [(3, "add", 2), (3, "set", 10000)])
def test_more_than_the_limit_is_refused_aloud_and_nothing_is_written(line):
    store = Store({3: 49})
    result = _run(store, line, step="checkout")
    assert store.items == {3: 49} and "не больше 50" in result.text
    assert not result.done and result.draft is None and "prepare" not in store.calls


def test_nothing_is_written_when_the_cart_is_already_so():
    store = Store({3: 2})
    assert "уже 2" in _run(store, (3, "set", 2)).text
    assert "и так нет" in _run(store, (1, "remove", 1)).text
    assert not [c for c in store.calls if c.startswith("set")]


def test_a_cart_changed_from_another_tab_is_counted_again():
    store = Store({3: 1}, meddling=1)
    result = _run(store, (3, "add", 2))
    # one here, one added next to it, two asked for
    assert store.items == {3: 4} and result.done


def test_a_cart_that_keeps_changing_is_left_alone():
    store = Store(meddling=2)
    result = _run(store, (3, "add", 2), step="checkout")
    assert store.items == {3: 2} and "меняется прямо сейчас" in result.text
    assert not result.done and result.draft is None and "prepare" not in store.calls


def test_less_in_stock_than_asked_is_said_and_not_turned_into_an_order():
    store = Store(stock=1)
    result = _run(store, (3, "add", 4), step="checkout")
    assert "в корзине теперь 1" in result.text
    assert result.draft is None and "prepare" not in store.calls


def test_an_order_is_only_prepared():
    result = _run(Store(), (3, "add", 2), step="checkout")
    assert result.draft.total == 200 and "когда вы нажмете" in result.text
    empty = _run(Store(), step="checkout")
    assert (empty.draft, empty.done, empty.text) == (None, False, "Корзина пуста.")


def test_the_last_order_is_told():
    assert "№12: «Готовится», сумма 250.50 ₴" in _run(Store(), step="status").text


def test_a_failure_before_the_first_write_can_be_repeated():
    store = Store()
    store.fail_on = (1, TimeoutError())
    with pytest.raises(TimeoutError):
        _run(store, (3, "add", 2))


def test_a_failure_after_a_write_is_an_answer_and_not_a_repeat():
    store = Store()
    store.fail_on = (3, TimeoutError())
    result = _run(store, (3, "add", 2), (1, "add", 1), step="checkout")
    assert store.items == {3: 2}
    assert result.cart_changed and not result.done and phrases.HALFWAY in result.text


class _Tokens:
    async def verify_token(self, token):
        if token != "good":
            return None
        return AccessToken(token=token, client_id="assistant", scopes=[], subject="7")


@pytest.fixture(scope="module")
def tools_url():
    server = MCPServer(
        "tools",
        token_verifier=_Tokens(),
        auth=AuthSettings(
            issuer_url="http://identity", resource_server_url=None, validate_token_resource=False
        ),
        subscriptions=False,
        log_level=None,
    )

    @server.tool()
    async def get_cart() -> Cart:
        return Cart(version=int(get_access_token().subject), items=[], total=0, limited_by_stock=[])

    @server.tool()
    async def prepare_order() -> Draft:
        raise ToolError("Корзина пуста")

    @server.tool()
    async def get_order_status() -> dict:
        return {"unexpected": True}

    with socket.create_server(("127.0.0.1", 0)) as free:
        port = free.getsockname()[1]
    hosts = [f"127.0.0.1:{port}", f"mcp:{port}"]
    app = server.streamable_http_app(
        stateless_http=True,
        json_response=True,
        transport_security=TransportSecuritySettings(allowed_hosts=hosts),
    )
    http = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    thread = threading.Thread(target=http.run, daemon=True)
    thread.start()
    while not http.started:
        time.sleep(0.02)
    yield f"http://127.0.0.1:{port}/mcp"
    http.should_exit = True
    thread.join(5)


def test_a_tool_is_called_for_the_holder_of_the_token(settings, tools_url):
    settings.MCP_URL = tools_url
    assert client.with_tools("good", lambda tools: tools.cart()).version == 7


def test_the_token_reaches_a_server_known_by_a_service_name(settings, tools_url, monkeypatch):
    # in the stack the tools are a neighbouring container over plain http, not a loopback address
    resolve = socket.getaddrinfo
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda host, *a, **kw: resolve("127.0.0.1" if host in ("mcp", b"mcp") else host, *a, **kw),
    )
    settings.MCP_URL = tools_url.replace("127.0.0.1", "mcp")
    assert client.with_tools("good", lambda tools: tools.cart()).version == 7


def test_a_refusal_of_the_storefront_keeps_its_words(settings, tools_url):
    settings.MCP_URL = tools_url

    async def work(tools):
        with pytest.raises(ToolRefused, match="Корзина пуста"):
            await tools.prepare()
        return "told"

    assert client.with_tools("good", work) == "told"


@pytest.mark.parametrize("token", ["other", ""])
def test_a_token_that_is_not_accepted_opens_nothing(settings, tools_url, token):
    settings.MCP_URL = tools_url
    with pytest.raises(OrderingUnavailable) as caught:
        client.with_tools(token, lambda tools: tools.cart())
    assert not token or token not in str(caught.value)


def test_an_answer_of_another_shape_is_not_trusted(settings, tools_url):
    settings.MCP_URL = tools_url
    with pytest.raises(OrderingUnavailable):
        client.with_tools("good", lambda tools: tools.last_order())


def test_tools_that_are_down_are_unavailable_and_quick(settings):
    with socket.create_server(("127.0.0.1", 0)) as closed:
        settings.MCP_URL = f"http://127.0.0.1:{closed.getsockname()[1]}/mcp"
    started = time.monotonic()
    with pytest.raises(OrderingUnavailable):
        client.with_tools("good", lambda tools: tools.cart())
    assert time.monotonic() - started < client.CALL_SECONDS + 3


def test_what_was_done_stands_when_the_connection_breaks_afterwards(settings, tools_url):
    settings.MCP_URL = tools_url
    store = Store()
    store.fail_on = (3, TimeoutError())
    lines = [Wanted(3, "Том Ям", "add", 1), Wanted(1, "Рамен", "add", 1)]
    result = client.with_tools("good", lambda tools: errand.run(store, lines, "cart"))
    assert result.cart_changed and phrases.HALFWAY in result.text


def test_a_name_with_its_own_quotes_is_not_quoted_twice():
    assert phrases.changed("Сет «Осака»", 0, 1, wanted=1) == "Добавил в корзину Сет «Осака» × 1."
    assert phrases.already("Том Ям", 2) == "«Том Ям»: в корзине уже 2."
