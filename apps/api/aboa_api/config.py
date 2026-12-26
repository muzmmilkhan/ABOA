import secrets
from functools import lru_cache
from typing import Literal

from pydantic import Field, model_validator

from aboa_common.settings import BaseServiceSettings


class ApiSettings(BaseServiceSettings):
    service_name: str = "aboa-api"
    api_prefix: str = "/api/v1"
    cors_origins: list[str] = Field(default_factory=lambda: ["http://localhost:5173"])

    # Authentication (HLD section 7.1). "dev" issues local tokens for seeded users and is only
    # permitted when ENVIRONMENT=dev. "oidc" validates IdP-issued JWTs via the issuer's JWKS.
    auth_mode: Literal["dev", "oidc"] = "dev"
    dev_jwt_secret: str = ""
    dev_token_ttl_seconds: int = 8 * 3600
    oidc_issuer: str = ""
    oidc_audience: str = ""
    oidc_client_id: str = ""  # public SPA client id, exposed via /auth/config
    oidc_jwks_url: str = ""  # defaults to <issuer>/.well-known/jwks.json
    oidc_scopes: str = "openid profile email"

    ws_auth_timeout_seconds: float = 5.0

    @model_validator(mode="after")
    def _check_auth(self) -> "ApiSettings":
        if self.auth_mode == "dev":
            if self.environment != "dev":
                raise ValueError("AUTH_MODE=dev is only allowed when ENVIRONMENT=dev")
            if not self.dev_jwt_secret:
                # Ephemeral: tokens stop working on restart, which is acceptable in dev.
                self.dev_jwt_secret = secrets.token_urlsafe(48)
            elif len(self.dev_jwt_secret) < 32:
                raise ValueError("DEV_JWT_SECRET must be at least 32 characters")
        elif not (self.oidc_issuer and self.oidc_audience):
            raise ValueError("AUTH_MODE=oidc requires OIDC_ISSUER and OIDC_AUDIENCE")
        return self

    @property
    def jwks_url(self) -> str:
        return self.oidc_jwks_url or f"{self.oidc_issuer.rstrip('/')}/.well-known/jwks.json"


@lru_cache
def get_settings() -> ApiSettings:
    return ApiSettings()
