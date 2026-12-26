"""Bearer token verification: dev HS256 tokens or OIDC RS256/ES256 tokens via JWKS."""

from datetime import UTC, datetime, timedelta
from typing import Any

import jwt

from aboa_api.config import ApiSettings

DEV_ISSUER = "aboa-dev"
DEV_AUDIENCE = "aboa-api"


class InvalidToken(Exception):
    pass


class TokenVerifier:
    def __init__(self, settings: ApiSettings, jwks_client: jwt.PyJWKClient | None = None) -> None:
        self.settings = settings
        self._jwks = jwks_client
        if settings.auth_mode == "oidc" and self._jwks is None:
            self._jwks = jwt.PyJWKClient(settings.jwks_url, cache_keys=True, lifespan=3600)

    def issue_dev_token(self, email: str) -> tuple[str, int]:
        if self.settings.auth_mode != "dev":
            raise InvalidToken("dev tokens are disabled")
        now = datetime.now(UTC)
        ttl = self.settings.dev_token_ttl_seconds
        claims = {
            "iss": DEV_ISSUER,
            "aud": DEV_AUDIENCE,
            "sub": f"dev:{email.lower()}",
            "email": email.lower(),
            "email_verified": True,
            "iat": now,
            "exp": now + timedelta(seconds=ttl),
        }
        return jwt.encode(claims, self.settings.dev_jwt_secret, algorithm="HS256"), ttl

    def verify(self, token: str) -> dict[str, Any]:
        try:
            if self.settings.auth_mode == "dev":
                claims: dict[str, Any] = jwt.decode(
                    token,
                    self.settings.dev_jwt_secret,
                    algorithms=["HS256"],
                    audience=DEV_AUDIENCE,
                    issuer=DEV_ISSUER,
                    options={"require": ["exp", "sub", "iss", "aud"]},
                )
                return claims
            assert self._jwks is not None
            key = self._jwks.get_signing_key_from_jwt(token)
            claims = jwt.decode(
                token,
                key.key,
                algorithms=["RS256", "ES256"],
                audience=self.settings.oidc_audience,
                issuer=self.settings.oidc_issuer,
                options={"require": ["exp", "sub", "iss", "aud"]},
            )
            return claims
        except jwt.PyJWTError as exc:
            raise InvalidToken(str(exc)) from exc


def verified_email(claims: dict[str, Any]) -> str | None:
    """Email is only trusted for first-login account binding when the IdP verified it."""
    email = claims.get("email")
    if isinstance(email, str) and claims.get("email_verified") is True:
        return email
    return None
