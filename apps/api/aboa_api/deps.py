"""Dependency injection: settings, Redis, DB sessions, authenticated principal, RBAC."""

from collections.abc import AsyncIterator, Callable, Coroutine
from typing import Annotated, Any

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aboa_api.auth.identity import resolve_principal
from aboa_api.auth.rbac import Principal, Role
from aboa_api.auth.tokens import InvalidToken, TokenVerifier
from aboa_api.config import ApiSettings
from aboa_api.errors import ProblemError
from aboa_common.db.session import tenant_session

_bearer = HTTPBearer(auto_error=False)


def get_settings(request: Request) -> ApiSettings:
    settings: ApiSettings = request.app.state.settings
    return settings


def get_redis(request: Request) -> Redis:
    redis: Redis = request.app.state.redis
    return redis


def get_sessionmaker(request: Request) -> async_sessionmaker[AsyncSession]:
    factory: async_sessionmaker[AsyncSession] = request.app.state.sessionmaker
    return factory


def get_verifier(request: Request) -> TokenVerifier:
    verifier: TokenVerifier = request.app.state.verifier
    return verifier


def _unauthorized(detail: str) -> ProblemError:
    return ProblemError(401, "Unauthorized", detail, headers={"WWW-Authenticate": "Bearer"})


async def authenticate(
    token: str, verifier: TokenVerifier, factory: async_sessionmaker[AsyncSession]
) -> Principal:
    try:
        claims = verifier.verify(token)
    except InvalidToken as exc:
        raise _unauthorized("Invalid or expired token") from exc
    principal = await resolve_principal(factory, claims)
    if principal is None:
        raise ProblemError(403, "Forbidden", "No ABOA account is provisioned for this identity")
    return principal


async def current_principal(
    creds: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
    verifier: Annotated[TokenVerifier, Depends(get_verifier)],
    factory: Annotated[async_sessionmaker[AsyncSession], Depends(get_sessionmaker)],
) -> Principal:
    if creds is None or creds.scheme.lower() != "bearer":
        raise _unauthorized("Missing bearer token")
    return await authenticate(creds.credentials, verifier, factory)


CurrentPrincipal = Annotated[Principal, Depends(current_principal)]


async def db_session(
    principal: CurrentPrincipal,
    factory: Annotated[async_sessionmaker[AsyncSession], Depends(get_sessionmaker)],
) -> AsyncIterator[AsyncSession]:
    """Tenant-scoped session: every transaction is confined to the caller's tenant by RLS."""
    async with tenant_session(factory, principal.tenant_id) as session:
        yield session


DbSession = Annotated[AsyncSession, Depends(db_session)]
RedisDep = Annotated[Redis, Depends(get_redis)]


def require(*roles: Role) -> Callable[[Principal], Coroutine[Any, Any, Principal]]:
    """Allow callers holding any of ``roles`` (business roles are ranked; admin implies all)."""

    async def checker(principal: CurrentPrincipal) -> Principal:
        if not principal.has_any(*roles):
            raise ProblemError(
                403, "Forbidden", f"Requires role: {' or '.join(r.value for r in roles)}"
            )
        return principal

    return checker
