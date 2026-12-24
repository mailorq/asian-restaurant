"""
the cart and the order as tools for a language model

whoever drives them can read the menu, change the customer's own cart and count an order. placing it, cancelling it
and everything staff do is not among the tools: an order starts only from the customer's confirmation on the page
"""

import datetime as dt
import functools
import uuid
from typing import Annotated, Literal

from asgiref.sync import ThreadSensitiveContext, sync_to_async
from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import close_old_connections
from django.db.models import Q
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.settings import AuthSettings
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from ninja.errors import HttpError
from pydantic import BaseModel, Field

from cart import service as cart_service
from common.ratelimit import charge
from mcp_server.auth import CustomerTokens
from menu.models import Product
from menu.schemas import ProductOut
from orders import drafts
from orders import service as order_service
from orders.models import Order

CALLS_PER_MINUTE = 60
FOUND_AT_MOST = 10
INT_MAX = 2**31 - 1

ProductId = Annotated[int, Field(ge=1, le=INT_MAX, description="id позиции меню")]


class Dish(BaseModel):
    product_id: int
    category: str
    name: str
    description: str
    price: float
    available: bool
    ingredients: list[str]
    allergens: list[str]
    allergens_declared: bool = Field(
        description="false: ресторан не указал аллергены, пустой список ничего не значит"
    )


class Dishes(BaseModel):
    dishes: list[Dish]


class CartLine(BaseModel):
    product_id: int
    name: str
    quantity: int
    price: float


class Cart(BaseModel):
    version: int = Field(description="передается в set_cart_item как expected_version")
    items: list[CartLine]
    total: float
    limited_by_stock: list[str] = Field(
        description="позиции, уменьшенные или убранные из-за остатка"
    )


class CartChange(BaseModel):
    applied: bool = Field(description="false: корзина успела измениться, ничего не записано")
    cart: Cart


class Draft(BaseModel):
    draft_id: uuid.UUID
    items: list[CartLine]
    total: float
    expires_at: dt.datetime


class OrderState(BaseModel):
    order_id: int
    status: str
    status_name: str
    total: float
    created_at: dt.datetime


server = MCPServer(
    "asian-restaurant-orders",
    instructions=(
        "Меню, корзина и расчет заказа одного покупателя. prepare_order только считает заказ: "
        "оформляет его сам покупатель кнопкой на сайте."
    ),
    token_verifier=CustomerTokens(settings.MCP_JWKS_URL),
    # the verifier checks the audience itself
    auth=AuthSettings(
        issuer_url=settings.MCP_JWKS_URL, resource_server_url=None, validate_token_resource=False
    ),
    subscriptions=False,
    log_level=None,
)


def _tool(*, reads_only: bool = False, repeatable: bool = True):
    def register(run):
        @functools.wraps(run)
        async def call(*args, **kwargs):
            # a thread of its own, as django gives a request, so its connection goes back to the pool with the call
            async with ThreadSensitiveContext():
                try:
                    return await run(*args, **kwargs)
                except (HttpError, order_service.CheckoutError) as exc:
                    raise ToolError(_explained(exc)) from exc
                finally:
                    await sync_to_async(close_old_connections)()

        hints = ToolAnnotations(
            read_only_hint=reads_only,
            destructive_hint=False,
            idempotent_hint=repeatable,
            open_world_hint=False,
        )
        return server.tool(annotations=hints)(call)

    return register


def _explained(exc: Exception) -> str:
    names = [i["name"] for i in getattr(exc, "items", []) if i.get("name")]
    return f"{exc}: {', '.join(names)}" if names else str(exc)


async def _customer():
    """the customer of this call; read every time, so an account blocked a second ago is refused"""
    token = get_access_token()
    users = get_user_model().objects.filter(is_active=True)
    user = await users.filter(pk=token.subject).afirst() if token else None
    if user is None:
        raise ToolError("Вход в аккаунт больше не действует")
    # by the customer: every call comes from the address of the assistant
    await sync_to_async(charge)(f"rl:mcp:user:{user.pk}", CALLS_PER_MINUTE, 60)
    return user


def _dish(product: Product) -> Dish:
    shown = ProductOut.from_orm(product)
    return Dish(
        product_id=shown.id,
        **shown.dict(
            include={
                "category",
                "name",
                "description",
                "price",
                "available",
                "ingredients",
                "allergens",
                "allergens_declared",
            }
        ),
    )


async def _cart(key: str) -> Cart:
    cart = await cart_service.snapshot(key)
    return Cart(
        version=cart["version"],
        items=[CartLine.model_validate(line, extra="ignore") for line in cart["items"]],
        total=cart["total"],
        limited_by_stock=[line["name"] for line in (*cart["adjustments"], *cart["removed_items"])],
    )


@_tool(reads_only=True)
async def search_menu(
    query: Annotated[str, Field(max_length=100, description="слова из названия или описания")] = "",
    category: Literal["dish", "drink", "dessert"] | None = None,
    max_price: Annotated[int | None, Field(ge=0, le=INT_MAX)] = None,
) -> Dishes:
    """Находит позиции меню, не больше 10."""
    await _customer()
    found = Product.objects.filter(is_active=True).prefetch_related("ingredients")
    for word in query.replace("\x00", "").split():
        found = found.filter(Q(name__icontains=word) | Q(description__icontains=word))
    if category:
        found = found.filter(category=category)
    if max_price is not None:
        found = found.filter(price__lte=max_price)
    return Dishes(dishes=[_dish(p) async for p in found.order_by("id")[:FOUND_AT_MOST]])


@_tool(reads_only=True)
async def get_product(product_id: ProductId) -> Dish:
    """Одна позиция меню: цена, наличие, состав, аллергены."""
    await _customer()
    found = Product.objects.filter(pk=product_id, is_active=True).prefetch_related("ingredients")
    product = await found.afirst()
    if product is None:
        raise ToolError("Такой позиции в меню нет")
    return _dish(product)


@_tool(reads_only=True)
async def get_cart() -> Cart:
    """Корзина покупателя."""
    return await _cart(await order_service.settled_cart_key(await _customer()))


@_tool()
async def set_cart_item(
    product_id: ProductId,
    quantity: Annotated[int, Field(ge=0, le=cart_service.MAX_QTY, description="0 убирает позицию")],
    expected_version: Annotated[int, Field(ge=0, description="version корзины, которую вы видели")],
) -> CartChange:
    """Задает, сколько этой позиции лежит в корзине."""
    user = await _customer()
    known = Product.objects.filter(pk=product_id, is_active=True)
    if quantity and not await known.aexists():
        raise ToolError("Такой позиции в меню нет")
    key = await order_service.settled_cart_key(user)
    try:
        await cart_service.set_qty(key, product_id, quantity, expected_version)
    except cart_service.CartConflict:
        return CartChange(applied=False, cart=await _cart(key))
    return CartChange(applied=True, cart=await _cart(key))


@_tool(repeatable=False)
async def prepare_order() -> Draft:
    """Считает заказ по корзине. Заказа еще нет: его подтверждает покупатель на сайте в течение 10 минут."""
    draft = await sync_to_async(drafts.prepare)(await _customer())
    return Draft(
        draft_id=draft.id,
        items=[
            CartLine(
                product_id=i["product_id"],
                name=i["name"],
                quantity=i["quantity"],
                price=float(i["unit_price"]),
            )
            for i in draft.items
        ],
        total=float(draft.total),
        expires_at=draft.expires_at,
    )


@_tool(reads_only=True)
async def get_order_status(
    order_id: Annotated[
        int | None, Field(ge=1, le=INT_MAX, description="без номера: последний заказ")
    ] = None,
) -> OrderState:
    """Статус заказа этого покупателя."""
    orders = Order.objects.filter(user=await _customer())
    if order_id is not None:
        orders = orders.filter(pk=order_id)
    order = await orders.order_by("-created_at", "-id").afirst()
    if order is None:
        raise ToolError("Такого заказа у вас нет" if order_id else "Заказов у вас пока нет")
    return OrderState(
        order_id=order.pk,
        status=order.status,
        status_name=order.get_status_display(),
        total=float(order.total),
        created_at=order.created_at,
    )
