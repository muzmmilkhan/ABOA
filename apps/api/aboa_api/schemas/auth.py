from typing import Literal
from uuid import UUID

from pydantic import BaseModel, EmailStr


class AuthConfig(BaseModel):
    mode: Literal["dev", "oidc"]
    issuer: str | None = None
    client_id: str | None = None
    scopes: str | None = None


class DevLoginRequest(BaseModel):
    email: EmailStr


class TokenResponse(BaseModel):
    access_token: str
    token_type: Literal["Bearer"] = "Bearer"  # noqa: S105 - OAuth token type, not a secret
    expires_in: int


class Me(BaseModel):
    user_id: UUID
    tenant_id: UUID
    email: str
    display_name: str | None
    roles: list[str]
