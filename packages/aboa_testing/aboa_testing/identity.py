"""Agent-identity helpers for tests: one throwaway Ed25519 key pair per test session."""

import uuid
from dataclasses import dataclass
from functools import cache

from aboa_common.agent_identity import AgentTokenIssuer, AgentTokenVerifier, generate_keypair


@dataclass(frozen=True)
class TestKeys:
    __test__ = False  # not a pytest test class

    private_pem: bytes
    public_pem: bytes

    def issuer(self, ttl_seconds: int = 300) -> AgentTokenIssuer:
        return AgentTokenIssuer(self.private_pem, ttl_seconds=ttl_seconds)

    def verifier(self) -> AgentTokenVerifier:
        return AgentTokenVerifier(self.public_pem)

    def token(
        self,
        scopes: list[str],
        *,
        agent_id: str = "agent:test",
        tenant_id: uuid.UUID | None = None,
        workflow_id: uuid.UUID | None = None,
    ) -> str:
        return self.issuer().mint(
            agent_id=agent_id,
            tenant_id=tenant_id or uuid.uuid4(),
            workflow_id=workflow_id,
            scopes=scopes,
        )


@cache
def test_keys() -> TestKeys:
    private_pem, public_pem = generate_keypair()
    return TestKeys(private_pem, public_pem)


test_keys.__test__ = False  # type: ignore[attr-defined]
