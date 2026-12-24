"""who a tool call is for: a token identity signed for this server, never one meant for another"""

import jwt
from asgiref.sync import sync_to_async
from mcp.server.auth.provider import AccessToken

from accounts.jwt_service import ALGORITHM, ISSUER, ORDERS_AUDIENCE

# identity issues these tokens to one client only
CLIENT = "assistant"


class CustomerTokens:
    def __init__(self, jwks_url: str) -> None:
        self._keys = jwt.PyJWKClient(jwks_url, timeout=3)

    async def verify_token(self, token: str) -> AccessToken | None:
        return await sync_to_async(self._verify, thread_sensitive=False)(token)

    def _verify(self, token: str) -> AccessToken | None:
        try:
            key = self._keys.get_signing_key_from_jwt(token)
            claims = jwt.decode(
                token,
                key.key,
                algorithms=[ALGORITHM],
                audience=ORDERS_AUDIENCE,
                issuer=ISSUER,
                options={"require": ["exp", "iat", "aud", "iss", "sub"]},
            )
        except jwt.PyJWKClientConnectionError:
            # whether the token is genuine is unknown, which is not the same as refused
            raise
        except jwt.PyJWTError:
            return None
        return AccessToken(
            token=token,
            client_id=CLIENT,
            scopes=[],
            expires_at=claims["exp"],
            subject=claims["sub"],
        )
