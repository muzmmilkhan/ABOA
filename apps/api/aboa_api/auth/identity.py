from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aboa_api.auth.rbac import Principal
from aboa_api.auth.tokens import verified_email


async def resolve_principal(
    factory: async_sessionmaker[AsyncSession], claims: dict[str, Any]
) -> Principal | None:
    """Map verified token claims to a provisioned user (no tenant context yet)."""
    async with factory() as session, session.begin():
        row = (
            await session.execute(
                text("SELECT * FROM aboa_resolve_identity(:sub, :email)"),
                {"sub": str(claims["sub"]), "email": verified_email(claims)},
            )
        ).first()
    if row is None:
        return None
    return Principal(
        user_id=row.user_id,
        tenant_id=row.tenant_id,
        email=str(row.email),
        display_name=row.display_name,
        roles=frozenset(row.roles or ()),
    )
