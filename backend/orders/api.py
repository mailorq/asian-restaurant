import uuid

from ninja import Router, Status
from ninja.errors import HttpError
from ninja.security import django_auth

from common.ratelimit import rate_limit
from config.pagination import DEFAULT_PAGE_SIZE, paginate
from orders import drafts, service
from orders import geocode as geo
from orders.models import DeliveryAddress, Order
from orders.schemas import (
    AddressVerifyIn,
    AddressVerifyOut,
    CheckoutErrorOut,
    CheckoutIn,
    DraftConfirmIn,
    LastAddressOut,
    OrderOut,
    PagedOrders,
)

router = Router(tags=["orders"], auth=django_auth)

CHECKOUT_LIMIT = dict(scope="checkout", limit=10, window=60)
GEOCODE_LIMIT = dict(scope="geocode", limit=20, window=60)

# what the customer has to look at again; anything else is wrong with the request itself
CONFLICTS = frozenset(
    {"cart_changed", "price_changed", "checkout_replayed", "cart_needs_review", "draft_expired"}
)


def _with_relations(queryset):
    return queryset.select_related("delivery_address").prefetch_related("items")


@router.post("/address/verify", response=AddressVerifyOut)
@rate_limit(**GEOCODE_LIMIT)
def verify_address(request, data: AddressVerifyIn):
    try:
        result = geo.geocode(data.address)
    except geo.GeocoderUnavailable as exc:
        raise HttpError(503, "Проверка адреса временно недоступна. Повторите позже.") from exc
    return {
        "verified": result.found,
        "display_name": result.display_name,
        "lat": result.lat,
        "lng": result.lng,
    }


@router.get("/address/last", response=LastAddressOut)
def last_address(request):
    address = (
        DeliveryAddress.objects.filter(user=request.auth).order_by("-created_at").first()
    )
    if address is None:
        return {"address": "", "is_verified": False}
    return {"address": address.address, "is_verified": address.is_verified}


def _refused(exc: service.CheckoutError) -> Status:
    status = 409 if exc.code in CONFLICTS else 422
    return Status(status, {"code": exc.code, "message": exc.message, "items": exc.items})


@router.post("/checkout", response={200: OrderOut, 409: CheckoutErrorOut, 422: CheckoutErrorOut})
@rate_limit(**CHECKOUT_LIMIT)
def checkout(request, data: CheckoutIn):
    try:
        order = service.checkout(
            request.auth, data.address, data.payment_method, data.idempotency_key, data.recipient_name
        )
    except service.CheckoutError as exc:
        return _refused(exc)
    return Status(200, _with_relations(Order.objects).get(pk=order.pk))


@router.post(
    "/drafts/{draft_id}/confirm",
    response={200: OrderOut, 409: CheckoutErrorOut, 422: CheckoutErrorOut},
)
@rate_limit(**CHECKOUT_LIMIT)
def confirm_draft(request, draft_id: uuid.UUID, data: DraftConfirmIn):
    try:
        order = drafts.confirm(
            request.auth, draft_id, data.address, data.payment_method, data.recipient_name
        )
    except service.CheckoutError as exc:
        return _refused(exc)
    return Status(200, _with_relations(Order.objects).get(pk=order.pk))


@router.get("", response=PagedOrders)
def list_orders(request, page: int = 1, page_size: int = DEFAULT_PAGE_SIZE):
    qs = _with_relations(Order.objects.filter(user=request.auth)).order_by("-created_at", "-id")
    return paginate(qs, page, page_size)


@router.get("/{order_id}", response=OrderOut)
def get_order(request, order_id: int):
    order = _with_relations(Order.objects.filter(user=request.auth, id=order_id)).first()
    if order is None:
        raise HttpError(404, "Заказ не найден")
    return order
