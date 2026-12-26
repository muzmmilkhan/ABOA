from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, StringConstraints

# Deliberately not pydantic's EmailStr: its validator rejects special-use domains such as
# .local and .test, which is exactly what seeded dev users and test fixtures use. Dev login only
# needs a well-formed address; the account lookup is the real check.
DevEmail = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, to_lower=True, max_length=254, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$"
    ),
]


class AuthConfig(BaseModel):
    mode: Literal["dev", "oidc"]
    issuer: str | None = None
    client_id: str | None = None
    scopes: str | None = None


class DevLoginRequest(BaseModel):
    email: DevEmail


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
