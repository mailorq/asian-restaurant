"""the storefront's cart and order tools, called over mcp on behalf of one customer"""

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable

from django.conf import settings
from mcp import Client
from mcp.client.oauth import BearerAuth
from pydantic import BaseModel

logger = logging.getLogger("assistant.ordering")

PROTOCOL = "2026-07-28"
CALL_SECONDS = 5
# all the calls of one message together
DEADLINE_SECONDS = 20


class OrderingUnavailable(Exception):
    """the tools could not be reached, or answered with something else than they promise"""


class ToolRefused(Exception):
    """the storefront said no, in words meant for the customer"""


class Line(BaseModel):
    product_id: int
    name: str
    quantity: int
    price: float


class Cart(BaseModel):
    version: int
    items: list[Line]
    total: float
    limited_by_stock: list[str]

    def quantity(self, product_id: int) -> int:
        return next((i.quantity for i in self.items if i.product_id == product_id), 0)


class CartChange(BaseModel):
    applied: bool
    cart: Cart


class Draft(BaseModel):
    draft_id: str
    items: list[Line]
    total: float
    expires_at: str


class OrderState(BaseModel):
    order_id: int
    status_name: str
    total: float


class Tools:
    def __init__(self, client: Client) -> None:
        self._client = client
        self._deadline = time.monotonic() + DEADLINE_SECONDS

    async def _call[T: BaseModel](self, name: str, result: type[T], **arguments) -> T:
        if time.monotonic() > self._deadline:
            raise OrderingUnavailable("deadline")
        reply = await self._client.call_tool(name, arguments)
        if reply.is_error:
            raise ToolRefused(" ".join(getattr(part, "text", "") for part in reply.content))
        return result.model_validate(reply.structured_content)

    async def cart(self) -> Cart:
        return await self._call("get_cart", Cart)

    async def set_item(self, product_id: int, quantity: int, version: int) -> CartChange:
        return await self._call(
            "set_cart_item",
            CartChange,
            product_id=product_id,
            quantity=quantity,
            expected_version=version,
        )

    async def prepare(self) -> Draft:
        return await self._call("prepare_order", Draft)

    async def last_order(self) -> OrderState:
        return await self._call("get_order_status", OrderState)


def with_tools[T](token: str, work: Callable[[Tools], Awaitable[T]]) -> T:
    """runs the work over one connection; whatever it returned stands, however the connection ended"""
    outcome: list[T] = []

    async def run() -> None:
        client = Client(
            settings.MCP_URL,
            # plain http to a neighbour on a network with nobody else; the sdk refuses that unless told
            auth=BearerAuth(token, allow_insecure_http=True),
            mode=PROTOCOL,
            read_timeout_seconds=CALL_SECONDS,
            # the results are checked by the classes above, without a listing before each call
            validate_tool_results=False,
            keep_open_on_network_error=True,
            cache=None,
        )
        async with client:
            outcome.append(await work(Tools(client)))

    try:
        asyncio.run(run())
    except Exception as exc:
        if not outcome:
            raise OrderingUnavailable(_named(exc)) from exc
        logger.warning("the connection ended badly", extra={"reason": _named(exc)})
    return outcome[0]


def _named(exc: BaseException) -> str:
    # the names alone: the text of a transport error may quote the request
    if isinstance(exc, BaseExceptionGroup):
        return ", ".join(_named(e) for e in exc.exceptions)
    return type(exc).__name__
