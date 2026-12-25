"""what the assistant is told about whoever is asking, and what it is not"""

import jwt as pyjwt
import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import Client

from accounts import jwt_service
from accounts.roles import StaffRole

pytestmark = pytest.mark.django_db

URL = "/api/assistant/token"


@pytest.fixture(autouse=True)
def _enabled(settings):
    settings.ASSISTANT_ENABLED = True


def _claims(response):
    assert response.status_code == 200, response.content
    key = pyjwt.PyJWK(jwt_service.public_jwks()["keys"][0]).key
    return pyjwt.decode(
        response.json()["token"], key, algorithms=["RS256"], audience="assistant", issuer="identity"
    )


def _staff(role):
    account = get_user_model().objects.create_user(username=f"u-{role}", password="Pass!2345")
    account.groups.add(Group.objects.get_or_create(name=role)[0])
    return account


def test_with_the_assistant_off_there_is_no_token(api, settings):
    assert api.get("/api/assistant").json() == {"enabled": True}
    settings.ASSISTANT_ENABLED = False
    assert api.get("/api/assistant").json() == {"enabled": False}
    assert api.post(URL, {}).status_code == 404


def test_a_guest_stays_the_same_guest_until_the_cookie_is_gone(api):
    first, second = _claims(api.post(URL, {})), _claims(api.post(URL, {}))
    assert first["role"] == "guest" and first["sub"].startswith("guest:")
    assert first["sub"] == second["sub"] and first["jti"] != second["jti"]
    cookie = api.cookies["assistant_guest"]
    assert cookie["httponly"] and cookie["samesite"] == "Lax" and cookie["path"] == "/api/assistant"
    api.cookies["assistant_guest"] = "guest-of-someone-else"
    assert _claims(api.post(URL, {}))["sub"] not in (first["sub"], "guest:guest-of-someone-else")


def test_a_customer_is_named_by_id_and_nothing_personal(api, user):
    api.force_login(user)
    claims = _claims(api.post(URL, {}))
    assert (claims["sub"], claims["role"], claims["mode"]) == (str(user.pk), "customer", "customer")
    assert claims["exp"] - claims["iat"] == 300
    assert set(claims) == {"iss", "aud", "sub", "role", "mode", "net", "jti", "iat", "exp"}
    assert "127.0.0.1" not in str(claims)


@pytest.mark.parametrize(
    ("role", "named"), [(StaffRole.OPERATOR, "operator"), (StaffRole.MANAGER, "manager")]
)
def test_staff_ask_in_either_mode_under_their_role(api, role, named):
    api.force_login(_staff(role))
    for mode in ("staff", "customer"):
        claims = _claims(api.post(URL, {"mode": mode}))
        assert (claims["role"], claims["mode"]) == (named, mode)


def test_an_admin_is_told_apart_from_a_manager(api, superuser):
    api.force_login(superuser)
    assert _claims(api.post(URL, {"mode": "staff"}))["role"] == "admin"


def test_the_staff_mode_is_closed_to_everyone_else(api, user):
    assert api.post(URL, {"mode": "staff"}).status_code == 403
    api.force_login(user)
    assert api.post(URL, {"mode": "staff"}).status_code == 403
    assert api.post(URL, {"mode": "admin"}).status_code == 422


def test_the_address_is_kept_apart_without_being_told(client):
    def asked_from(address):
        return _claims(client.post(URL, {}, content_type="application/json", REMOTE_ADDR=address))["net"]

    assert asked_from("10.0.0.1") == asked_from("10.0.0.1") != asked_from("10.0.0.2")


def test_the_token_opens_nothing_else(api, employee_user):
    api.force_login(employee_user)
    token = api.post(URL, {"mode": "staff"}).json()["token"]
    key = pyjwt.PyJWK(jwt_service.public_jwks()["keys"][0]).key
    with pytest.raises(pyjwt.InvalidAudienceError):
        pyjwt.decode(token, key, algorithms=["RS256"], audience="operations", issuer="identity")


def test_a_foreign_page_cannot_ask_for_a_token(user):
    client = Client(enforce_csrf_checks=True)
    client.force_login(user)
    assert client.post(URL, "{}", content_type="application/json").status_code == 403


def test_a_token_is_not_issued_for_another_tabs_account(api, user):
    api.force_login(user)
    assert api.post(URL, {}, headers={"X-Account": "999999"}).status_code == 409


def test_tokens_are_limited_by_address(api):
    statuses = [api.post(URL, {}).status_code for _ in range(21)]
    assert statuses[:20] == [200] * 20 and statuses[20] == 429


def _orders_claims(token, audience="mcp"):
    key = pyjwt.PyJWK(jwt_service.public_jwks()["keys"][0]).key
    return pyjwt.decode(token, key, algorithms=["RS256"], audience=audience, issuer="identity")


def test_only_a_signed_in_customer_gets_a_token_for_the_cart(api, user, employee_user):
    assert api.post(URL, {}).json()["orders_token"] is None
    api.force_login(employee_user)
    assert api.post(URL, {"mode": "staff"}).json()["orders_token"] is None
    api.force_login(user)
    issued = api.post(URL, {}).json()
    claims = _orders_claims(issued["orders_token"])
    assert set(claims) == {"iss", "aud", "sub", "jti", "iat", "exp"}
    assert claims["sub"] == str(user.pk) and claims["exp"] - claims["iat"] == 300
    with pytest.raises(pyjwt.InvalidAudienceError):
        _orders_claims(issued["orders_token"], audience="assistant")
    with pytest.raises(pyjwt.InvalidAudienceError):
        _orders_claims(issued["token"])
