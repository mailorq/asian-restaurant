"""who is asking: a short-lived token the storefront signs, never anything the page says about itself"""

import threading
import time
from dataclasses import dataclass

import jwt
from django.conf import settings
from ninja.security import HttpBearer

ISSUER = "identity"
AUDIENCE = "assistant"

CUSTOMER_MODE = "customer"
STAFF_MODE = "staff"
GUEST = "guest"
STAFF_AUDIENCES = {
    "operator": ("public", "operator"),
    "manager": ("public", "operator", "manager"),
    "admin": ("public", "operator", "manager", "admin"),
}
ROLES = frozenset({GUEST, "customer", *STAFF_AUDIENCES})

# a token may name any key id, so an unknown one asks identity for its keys at most this often
KEYS_REFRESH_SECONDS = 30
# after identity failed to answer, the others are refused at once instead of each waiting for the same timeout
KEYS_RETRY_SECONDS = 3


class SigningKeysUnavailable(Exception):
    """identity's keys could not be fetched, so whether a token is genuine cannot be told"""


@dataclass(frozen=True)
class Principal:
    subject: str
    role: str
    mode: str
    # an opaque name of the address the token was issued to, for the limits alone
    address: str

    @property
    def is_guest(self) -> bool:
        return self.role == GUEST

    @property
    def audiences(self) -> tuple[str, ...]:
        """the parts of the knowledge base this person may be answered from"""
        return STAFF_AUDIENCES[self.role] if self.mode == STAFF_MODE else ("public",)


class _Keys:
    def __init__(self) -> None:
        self._keys: dict[str, object] = {}
        self._asked_at = float("-inf")
        self._failed_at = float("-inf")
        self._lock = threading.Lock()

    def get(self, kid: str):
        found = self._keys.get(kid)
        if found is not None:
            return found
        with self._lock:
            if kid not in self._keys and time.monotonic() - self._asked_at >= KEYS_REFRESH_SECONDS:
                self._fetch()
        return self._keys.get(kid)

    def _fetch(self) -> None:
        if time.monotonic() - self._failed_at < KEYS_RETRY_SECONDS:
            raise SigningKeysUnavailable
        try:
            keys = jwt.PyJWKClient(
                settings.IDENTITY_JWKS_URL, cache_keys=False, timeout=3
            ).get_signing_keys()
        except (jwt.PyJWKClientError, jwt.PyJWKSetError) as exc:
            self._failed_at = time.monotonic()
            raise SigningKeysUnavailable from exc
        self._keys = {key.key_id: key.key for key in keys}
        self._asked_at = time.monotonic()


_keys = _Keys()


def _signing_key(token: str):
    return _keys.get(str(jwt.get_unverified_header(token).get("kid", "")))


def principal_of(token: str) -> Principal | None:
    try:
        key = _signing_key(token)
        if key is None:
            return None
        claims = jwt.decode(
            token,
            key,
            algorithms=["RS256"],
            audience=AUDIENCE,
            issuer=ISSUER,
            options={"require": ["exp", "iat", "aud", "iss", "sub"]},
        )
    except jwt.PyJWTError:
        return None
    subject, role, mode, address = (claims.get(k) for k in ("sub", "role", "mode", "net"))
    if not all(isinstance(v, str) and 0 < len(v) <= 80 for v in (subject, role, mode, address)):
        return None
    # the storefront refuses these pairs too; a staff answer must not depend on one check in another service
    if role not in ROLES or mode not in (CUSTOMER_MODE, STAFF_MODE):
        return None
    if mode == STAFF_MODE and role not in STAFF_AUDIENCES:
        return None
    return Principal(subject, role, mode, address)


class AssistantAuth(HttpBearer):
    def authenticate(self, request, token: str) -> Principal | None:
        return principal_of(token)
