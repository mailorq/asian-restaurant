"""the menu as the storefront sells it now, read from its public api"""

from dataclasses import dataclass

import httpx
from django.conf import settings
from pydantic import BaseModel, TypeAdapter, ValidationError

from config.db import release_connection

TIMEOUT = httpx.Timeout(3, connect=1)


class MenuUnavailable(Exception):
    pass


class _Product(BaseModel):
    id: int
    category: str
    name: str
    description: str = ""
    price: float
    image: str | None = None
    ingredients: list[str] = []
    allergens: list[str] = []
    # a storefront that does not say whether allergens were filled in is read as "not filled in"
    allergens_declared: bool = False
    available: bool


_PRODUCTS = TypeAdapter(list[_Product])


@dataclass(frozen=True)
class Dish:
    id: int
    category: str
    name: str
    description: str
    price: float
    image: str | None
    ingredients: tuple[str, ...]
    allergens: tuple[str, ...]
    allergens_declared: bool
    available: bool


def load_menu(transport: httpx.BaseTransport | None = None) -> list[Dish]:
    release_connection()
    try:
        with httpx.Client(
            base_url=settings.STOREFRONT_URL, timeout=TIMEOUT, transport=transport
        ) as client:
            response = client.get("/api/menu/products")
            response.raise_for_status()
            products = _PRODUCTS.validate_python(response.json())
    except (httpx.HTTPError, ValueError, ValidationError) as exc:
        raise MenuUnavailable(type(exc).__name__) from exc
    return [
        Dish(
            p.id,
            p.category,
            p.name,
            p.description,
            p.price,
            p.image,
            tuple(p.ingredients),
            tuple(a.casefold() for a in p.allergens),
            p.allergens_declared,
            p.available,
        )
        for p in products
    ]
