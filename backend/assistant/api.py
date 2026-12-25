"""the assistant's way in: this server says who is asking, the assistant itself never sees a session or an address"""

import secrets
from typing import Literal

from django.conf import settings
from django.http import HttpResponse
from django.utils.crypto import salted_hmac
from ninja import Router, Schema
from ninja.errors import HttpError

from accounts.jwt_service import NotAuthorized, issue_assistant_token, issue_orders_token
from common.ratelimit import client_ip, rate_limit

router = Router(tags=["assistant"])

GUEST_COOKIE = "assistant_guest"
GUEST_SALT = "assistant.guest"
GUEST_MAX_AGE = 30 * 24 * 60 * 60


class AssistantOut(Schema):
    enabled: bool


class TokenIn(Schema):
    mode: Literal["customer", "staff"] = "customer"


class TokenOut(Schema):
    token: str
    expires_in: int
    # for a signed in customer alone: a guest has no orders, and the staff mode does not order
    orders_token: str | None


@router.get("", response=AssistantOut, auth=None)
def assistant(request):
    return {"enabled": settings.ASSISTANT_ENABLED}


def _guest(request, response: HttpResponse) -> str:
    known = request.get_signed_cookie(
        GUEST_COOKIE, default=None, salt=GUEST_SALT, max_age=GUEST_MAX_AGE
    )
    guest = known or secrets.token_urlsafe(16)
    if known is None:
        response.set_signed_cookie(
            GUEST_COOKIE,
            guest,
            salt=GUEST_SALT,
            max_age=GUEST_MAX_AGE,
            httponly=True,
            secure=settings.SESSION_COOKIE_SECURE,
            samesite="Lax",
            path="/api/assistant",
        )
    return guest


@router.post("/token", response=TokenOut, auth=None)
@rate_limit("assistant-token", limit=20, window=60)
def token(request, response: HttpResponse, data: TokenIn):
    if not settings.ASSISTANT_ENABLED:
        raise HttpError(404, "Not Found")
    user = request.user if request.user.is_authenticated else None
    try:
        issued, ttl = issue_assistant_token(
            user,
            guest=None if user else _guest(request, response),
            mode=data.mode,
            # one address stays one address for the limits without the assistant learning which
            address=salted_hmac("assistant.address", client_ip(request)).hexdigest()[:24],
        )
    except NotAuthorized as exc:
        raise HttpError(403, "Помощник для сотрудников вам недоступен") from exc
    orders = issue_orders_token(user) if user and data.mode == "customer" else None
    return {"token": issued, "expires_in": ttl, "orders_token": orders}
