"""an order someone else prepared: what the customer confirms is what they get, once, or nothing"""

import datetime as dt
import uuid
from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.test import Client
from django.utils import timezone

from cart import service as cart_service
from menu.models import Product
from orders import drafts
from orders import service as order_service
from orders.models import DeliveryAddress, Order, OrderDraft
from orders.service import CheckoutError
from tests.concurrency import Writer

pytestmark = pytest.mark.django_db

FORM = {"address": "ул. Пушкина, 12", "payment_method": "card", "recipient_name": "Анна"}


def _url(draft_id):
    return f"/api/orders/drafts/{draft_id}/confirm"


@pytest.fixture
def soup(make_product):
    return make_product(name="Суп", price="120.50", stock=10)


@pytest.fixture
def draft(user, soup, seed_cart):
    seed_cart(user.id, {soup.id: 2}, version=3)
    return drafts.prepare(user)


def _nothing_was_sold(soup):
    assert not Order.objects.exists() and not DeliveryAddress.objects.exists()
    assert Product.objects.get(pk=soup.pk).stock_quantity == 10


def test_a_prepared_order_is_counted_and_nothing_else(user, soup, draft):
    assert draft.total == Decimal("241.00")
    assert draft.items == [
        {"product_id": soup.id, "name": "Суп", "quantity": 2, "unit_price": "120.50"}
    ]
    assert cart_service.read_sync(cart_service.user_key(user.id)).items == {soup.id: 2}
    _nothing_was_sold(soup)


def test_a_confirmation_places_the_order_once(api, user, soup, draft):
    api.force_login(user)
    first = api.post(_url(draft.id), FORM)
    assert first.status_code == 200, first.content
    body = first.json()
    assert (body["total"], body["address"], body["contact_name"]) == (
        241.0,
        FORM["address"],
        "Анна",
    )
    assert cart_service.read_sync(cart_service.user_key(user.id)).items == {}
    assert not OrderDraft.objects.exists()
    # the answer was lost and the button pressed again
    assert api.post(_url(draft.id), FORM).json()["id"] == body["id"]
    assert Order.objects.count() == 1
    other = api.post(_url(draft.id), {**FORM, "address": "ул. Другая, 5"})
    assert (other.status_code, other.json()["code"]) == (409, "checkout_replayed")
    assert Product.objects.get(pk=soup.pk).stock_quantity == 8


def test_a_cart_that_moved_on_is_not_ordered(api, user, soup, draft):
    api.force_login(user)
    api.put(f"/api/cart/items/{soup.id}", {"quantity": 5})
    refused = api.post(_url(draft.id), FORM)
    assert (refused.status_code, refused.json()["code"]) == (409, "cart_changed")
    _nothing_was_sold(soup)


def test_a_cart_of_the_same_version_built_anew_is_not_ordered(api, user, soup, draft, seed_cart):
    cart_service._sync_redis().delete(cart_service.user_key(user.id))
    seed_cart(user.id, {soup.id: 9}, version=3)
    api.force_login(user)
    assert api.post(_url(draft.id), FORM).json()["code"] == "cart_changed"
    _nothing_was_sold(soup)


def test_a_price_changed_after_the_count_is_not_charged(api, user, soup, draft):
    Product.objects.filter(pk=soup.pk).update(price="150.00")
    api.force_login(user)
    refused = api.post(_url(draft.id), FORM)
    assert (refused.status_code, refused.json()["code"]) == (409, "price_changed")
    _nothing_was_sold(soup)


def test_a_price_changed_while_the_order_is_being_placed_is_not_charged(
    user, soup, draft, monkeypatch
):
    geocode = order_service._geocode_safe

    def slow(address):
        Product.objects.filter(pk=soup.pk).update(price="150.00")
        return geocode(address)

    monkeypatch.setattr(order_service, "_geocode_safe", slow)
    with pytest.raises(CheckoutError) as refused:
        drafts.confirm(user, draft.id, FORM["address"], "cash", "")
    assert refused.value.code == "price_changed"
    _nothing_was_sold(soup)


def test_an_old_count_is_not_an_order(api, user, soup, draft):
    OrderDraft.objects.update(expires_at=timezone.now() - dt.timedelta(seconds=1))
    api.force_login(user)
    refused = api.post(_url(draft.id), FORM)
    assert (refused.status_code, refused.json()["code"]) == (409, "draft_expired")
    _nothing_was_sold(soup)


def test_only_its_customer_confirms_a_draft(api, soup, draft):
    stranger = get_user_model().objects.create_user(username="stranger", password="Pass!2345")
    assert api.post(_url(draft.id), FORM).status_code == 401
    api.force_login(stranger)
    for draft_id in (draft.id, uuid.uuid4()):
        assert api.post(_url(draft_id), FORM).json()["code"] == "draft_expired"
    assert OrderDraft.objects.filter(pk=draft.id).exists()
    _nothing_was_sold(soup)


def test_a_confirmation_comes_from_the_page_and_its_own_account(user, soup, draft):
    client = Client(enforce_csrf_checks=True)
    client.force_login(user)
    assert client.post(_url(draft.id), FORM, content_type="application/json").status_code == 403
    client = Client()
    client.force_login(user)
    other = client.post(
        _url(draft.id), FORM, content_type="application/json", headers={"X-Account": "999999"}
    )
    assert (other.status_code, other.json()["code"]) == (409, "account_changed")
    _nothing_was_sold(soup)


def test_a_new_count_replaces_the_previous_one(user, draft):
    again = drafts.prepare(user)
    assert list(OrderDraft.objects.values_list("pk", flat=True)) == [again.pk] != [draft.pk]


@pytest.mark.django_db(transaction=True)
def test_two_counts_at_once_leave_one_draft(user, soup, seed_cart):
    seed_cart(user.id, {soup.id: 1})
    writers = [Writer(f"w{n}", lambda: drafts.prepare(user)) for n in range(4)]
    for writer in writers:
        writer.start()
    for writer in writers:
        writer.join(15)
    assert [w.error for w in writers] == [None] * 4
    assert OrderDraft.objects.count() == 1


@pytest.mark.parametrize(("quantity", "code"), [(0, "empty_cart"), (11, "cart_changed")])
def test_a_cart_that_cannot_be_ordered_is_not_counted(user, soup, seed_cart, quantity, code):
    seed_cart(user.id, {soup.id: quantity} if quantity else {})
    with pytest.raises(CheckoutError) as refused:
        drafts.prepare(user)
    assert refused.value.code == code and not OrderDraft.objects.exists()
