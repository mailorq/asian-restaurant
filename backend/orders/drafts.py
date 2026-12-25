"""an order prepared for the customer by someone else: only the customer's own confirmation places it"""

import datetime as dt
import uuid
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils import timezone

from menu.models import Product
from orders import service
from orders.models import Order, OrderDraft

LIFETIME = dt.timedelta(minutes=10)


def prepare(user) -> OrderDraft:
    cart = service.cart_to_order(user)
    products = {p.id: p for p in Product.objects.filter(id__in=list(cart.items))}
    service.refuse_unsellable(products, cart.items)
    items = [
        {
            "product_id": product_id,
            "name": products[product_id].name,
            "quantity": quantity,
            "unit_price": str(products[product_id].price),
        }
        for product_id, quantity in cart.items.items()
    ]
    with transaction.atomic():
        # two at once would both find no draft to replace
        get_user_model().objects.select_for_update(no_key=True).filter(pk=user.pk).first()
        OrderDraft.objects.filter(user=user).delete()
        return OrderDraft.objects.create(
            user=user,
            cart_id=cart.cart_id,
            cart_version=cart.version,
            items=items,
            total=sum(Decimal(i["unit_price"]) * i["quantity"] for i in items),
            expires_at=timezone.now() + LIFETIME,
        )


def confirm(
    user, draft_id: uuid.UUID, address: str, payment_method: str, recipient_name: str
) -> Order:
    # the draft names the order it becomes, so a confirmation sent twice finds that order
    key = f"draft:{draft_id}"
    draft = OrderDraft.objects.filter(pk=draft_id, user=user).first()
    placed = Order.objects.filter(user=user, idempotency_key=key).exists()
    if not placed and (draft is None or draft.expires_at <= timezone.now()):
        raise service.CheckoutError(
            "draft_expired", "Расчет заказа устарел - подготовьте его заново"
        )
    agreed = draft and service.AgreedCart(
        cart_id=draft.cart_id,
        version=draft.cart_version,
        prices={i["product_id"]: Decimal(i["unit_price"]) for i in draft.items},
    )
    order = service.checkout(user, address, payment_method, key, recipient_name, agreed)
    OrderDraft.objects.filter(pk=draft_id, user=user).delete()
    return order
