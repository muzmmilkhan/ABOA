"""Roles and checks (HLD section 7.1).

Business roles are ranked (viewer < rep < approver < admin), so "rep+" means rep, approver, or
admin. ``platform_engineer`` and ``security_auditor`` are separate capabilities that only admin
also implies.
"""

from dataclasses import dataclass, field
from enum import StrEnum
from uuid import UUID


class Role(StrEnum):
    VIEWER = "viewer"
    REP = "rep"
    APPROVER = "approver"
    ADMIN = "admin"
    PLATFORM_ENGINEER = "platform_engineer"
    SECURITY_AUDITOR = "security_auditor"


_RANK = {Role.VIEWER: 0, Role.REP: 1, Role.APPROVER: 2, Role.ADMIN: 3}


@dataclass(frozen=True)
class Principal:
    user_id: UUID
    tenant_id: UUID
    email: str
    display_name: str | None
    roles: frozenset[str] = field(default_factory=frozenset)

    def has(self, role: Role) -> bool:
        if role.value in self.roles or Role.ADMIN.value in self.roles:
            return True
        if role in _RANK:
            have = [_RANK[Role(r)] for r in self.roles if r in _RANK.keys()]
            return bool(have) and max(have) >= _RANK[role]
        return False

    def has_any(self, *roles: Role) -> bool:
        return any(self.has(r) for r in roles)

    @property
    def actor_id(self) -> str:
        return f"user:{self.user_id}"
