import time

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from chat import auth
from chat.auth import Principal, SigningKeysUnavailable, principal_of


@pytest.fixture(scope="module")
def key():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture(autouse=True)
def _known_key(key, monkeypatch):
    monkeypatch.setattr(auth, "_signing_key", lambda token: key.public_key())


def _token(key, algorithm="RS256", **changes):
    now = int(time.time())
    claims = {
        "iss": "identity",
        "aud": "assistant",
        "sub": "7",
        "role": "customer",
        "mode": "customer",
        "net": "a1",
        "iat": now,
        "exp": now + 60,
        **changes,
    }
    return jwt.encode({k: v for k, v in claims.items() if v is not None}, key, algorithm=algorithm)


def test_a_token_of_identity_names_the_person(key):
    assert principal_of(_token(key)) == Principal("7", "customer", "customer", "a1")


@pytest.mark.parametrize(
    "changes",
    [
        {"aud": "operations"},
        {"iss": "someone"},
        {"exp": 1},
        {"exp": None},
        {"sub": None},
        {"net": None},
        {"role": "owner"},
        {"role": ["admin"]},
        {"mode": "root"},
        {"mode": "staff"},
        {"mode": "staff", "role": "guest"},
        {"net": "x" * 81},
    ],
)
def test_a_token_with_anything_missing_or_foreign_is_refused(key, changes):
    assert principal_of(_token(key, **changes)) is None


def test_a_token_signed_by_another_key_is_refused():
    stranger = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    assert principal_of(_token(stranger)) is None
    assert principal_of(_token("x" * 32, algorithm="HS256")) is None
    assert principal_of("not.a.token") is None


@pytest.mark.parametrize(
    ("role", "mode", "audiences"),
    [
        ("admin", "customer", ("public",)),
        ("operator", "staff", ("public", "operator")),
        ("manager", "staff", ("public", "operator", "manager")),
        ("admin", "staff", ("public", "operator", "manager", "admin")),
    ],
)
def test_what_may_be_read_follows_the_role_and_the_mode(key, role, mode, audiences):
    assert principal_of(_token(key, role=role, mode=mode)).audiences == audiences


class Identity:
    def __init__(self, *results):
        self.results = list(results)
        self.asked = 0

    def __call__(self, *args, **kwargs):
        return self

    def get_signing_keys(self):
        self.asked += 1
        result = self.results.pop(0)
        if isinstance(result, Exception):
            raise result
        return [type("Key", (), {"key_id": kid, "key": kid.upper()}) for kid in result]


@pytest.fixture
def clock(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(auth.time, "monotonic", lambda: now[0])
    return now


def test_unknown_key_ids_do_not_flood_identity(monkeypatch, clock):
    identity = Identity(["a"], ["a", "b"])
    monkeypatch.setattr(auth.jwt, "PyJWKClient", identity)
    keys = auth._Keys()
    assert keys.get("a") == "A"
    assert [keys.get(f"made-up-{n}") for n in range(20)] == [None] * 20
    assert identity.asked == 1
    clock[0] += auth.KEYS_REFRESH_SECONDS
    assert (keys.get("b"), identity.asked) == ("B", 2)


def test_a_silent_identity_is_an_outage_and_not_a_bad_token(monkeypatch, clock):
    identity = Identity(jwt.PyJWKClientError("down"), ["a"])
    monkeypatch.setattr(auth.jwt, "PyJWKClient", identity)
    keys = auth._Keys()
    for _ in range(5):
        with pytest.raises(SigningKeysUnavailable):
            keys.get("a")
    assert identity.asked == 1
    clock[0] += auth.KEYS_RETRY_SECONDS
    assert keys.get("a") == "A"
