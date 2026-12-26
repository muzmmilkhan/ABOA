from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aboa_api.auth.identity import resolve_principal
from aboa_api.auth.tokens import TokenVerifier
from aboa_api.config import ApiSettings
from aboa_api.deps import CurrentPrincipal, get_sessionmaker, get_settings, get_verifier
from aboa_api.errors import ProblemError
from aboa_api.schemas.auth import AuthConfig, DevLoginRequest, Me, TokenResponse

router = APIRouter(prefix="/auth", tags=["auth"])


@router.get("/config")
async def auth_config(settings: Annotated[ApiSettings, Depends(get_settings)]) -> AuthConfig:
    """Public: tells the Control Center how to sign in."""
    if settings.auth_mode == "dev":
        return AuthConfig(mode="dev")
    return AuthConfig(
        mode="oidc",
        issuer=settings.oidc_issuer,
        client_id=settings.oidc_client_id,
        scopes=settings.oidc_scopes,
    )


@router.post("/dev-login")
async def dev_login(
    body: DevLoginRequest,
    settings: Annotated[ApiSettings, Depends(get_settings)],
    verifier: Annotated[TokenVerifier, Depends(get_verifier)],
    factory: Annotated[async_sessionmaker[AsyncSession], Depends(get_sessionmaker)],
) -> TokenResponse:
    """Dev only: sign in as a seeded user without an IdP. Disabled unless AUTH_MODE=dev."""
    if settings.auth_mode != "dev":
        raise ProblemError(404, "Not Found")
    token, ttl = verifier.issue_dev_token(str(body.email))
    if await resolve_principal(factory, verifier.verify(token)) is None:
        raise ProblemError(403, "Forbidden", "No ABOA account is provisioned for this email")
    return TokenResponse(access_token=token, expires_in=ttl)


@router.get("/me")
async def me(principal: CurrentPrincipal) -> Me:
    return Me(
        user_id=principal.user_id,
        tenant_id=principal.tenant_id,
        email=principal.email,
        display_name=principal.display_name,
        roles=sorted(principal.roles),
    )
