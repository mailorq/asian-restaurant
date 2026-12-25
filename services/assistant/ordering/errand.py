"""
what the customer asked to do with the cart, done step by step

the model only said which dishes and how many; every call and every word of the answer is decided here
"""

import logging
from dataclasses import dataclass, field
from typing import Literal

from ordering import phrases
from ordering.client import Cart, Draft, ToolRefused, Tools

logger = logging.getLogger("assistant.ordering")

QUANTITY_MAX = 50

Action = Literal["add", "less", "set", "remove"]
Step = Literal["cart", "checkout", "status"]


@dataclass(frozen=True)
class Wanted:
    product_id: int
    name: str
    action: Action
    quantity: int


@dataclass
class Result:
    text: str
    done: bool = True
    draft: Draft | None = None
    # the page has to read the cart again
    cart_changed: bool = False
    changed: list[int] = field(default_factory=list)


async def run(tools: Tools, wanted: list[Wanted], step: Step) -> Result:
    if step == "status" and not wanted:
        try:
            return Result(phrases.order_state(await tools.last_order()))
        except ToolRefused as exc:
            return Result(phrases.refused(exc), done=False)
    result = Result("")
    said: list[str] = []
    try:
        # a failure up to the first write changed nothing, so it is left to the caller
        cart = await tools.cart()
        for item in wanted:
            result.cart_changed = True
            cart = await _apply(tools, cart, item, said, result)
        if step == "checkout" and result.done:
            result.draft = await tools.prepare()
            said.append(phrases.PREPARED)
        else:
            said.append(phrases.cart_holds(cart))
    except ToolRefused as exc:
        result.done = False
        said.append(phrases.refused(exc))
    except Exception as exc:
        if not result.cart_changed:
            raise
        # part of it may be written: a repeat of the whole message would add the same dishes again
        logger.warning("an errand stopped halfway", extra={"reason": type(exc).__name__})
        result.done = False
        said.append(phrases.HALFWAY)
    result.text = " ".join(said)
    return result


async def _apply(tools: Tools, cart: Cart, item: Wanted, said: list[str], result: Result) -> Cart:
    for _ in range(2):
        had = cart.quantity(item.product_id)
        target = {
            "add": had + item.quantity,
            "less": max(had - item.quantity, 0),
            "set": item.quantity,
            "remove": 0,
        }[item.action]
        if target > max(had, QUANTITY_MAX):
            result.done = False
            said.append(phrases.too_many(item.name, QUANTITY_MAX))
            return cart
        if target == had:
            said.append(phrases.already(item.name, had))
            return cart
        try:
            change = await tools.set_item(item.product_id, target, cart.version)
        except ToolRefused as exc:
            result.done = False
            said.append(phrases.not_changed(item.name, exc))
            return cart
        cart = change.cart
        if change.applied:
            now = cart.quantity(item.product_id)
            said.append(phrases.changed(item.name, had, now, wanted=target))
            result.done = result.done and now == target
            result.changed.append(item.product_id)
            return cart
    # moved twice under this message: someone is changing the cart right now
    result.done = False
    said.append(phrases.moving(item.name))
    return cart
