"""Agent identity tokens (LLD section 5.4).

The agent runtime mints a short-lived JWT per (agent, workflow), signed with an Ed25519 private
key. MCP servers hold only the public key: they verify signature, issuer, audience, expiry,
tenant, and that the invoked tool is within the token's scopes. This is the second enforcement
layer behind the Tool Gateway, so a compromised or buggy worker path cannot call tools outside
an agent's permissions.

Key management: in deployed environments the private key comes from the secrets manager and is
mounted only into the worker. ``python -m aboa_common.agent_identity keygen DIR`` writes a dev
key pair (``agent-signing.pem`` for the worker, ``agent-verify.pem`` for MCP servers).
"""

import argparse
import os
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from uuid import UUID

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

ISSUER = "aboa-agent-runtime"
AUDIENCE = "aboa-mcp"
ALGORITHM = "EdDSA"
DEFAULT_TTL_SECONDS = 300
PRIVATE_KEY_FILE = "agent-signing.pem"
PUBLIC_KEY_FILE = "agent-verify.pem"


class AgentTokenError(Exception):
    """Token missing, invalid, expired, or not authorised for the requested tool."""


@dataclass(frozen=True)
class AgentClaims:
    agent_id: str
    tenant_id: UUID
    workflow_id: UUID | None
    scopes: frozenset[str]
    token_id: str
    expires_at: int

    def allows(self, tool: str) -> bool:
        return tool in self.scopes


def generate_keypair() -> tuple[bytes, bytes]:
    """Return (private_pem, public_pem) for a fresh Ed25519 key."""
    key = Ed25519PrivateKey.generate()
    private_pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    public_pem = key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    return private_pem, public_pem


def _load_private(pem: bytes | str) -> Ed25519PrivateKey:
    key = serialization.load_pem_private_key(pem.encode() if isinstance(pem, str) else pem, None)
    if not isinstance(key, Ed25519PrivateKey):
        raise AgentTokenError("agent signing key must be Ed25519")
    return key


def _load_public(pem: bytes | str) -> Ed25519PublicKey:
    key = serialization.load_pem_public_key(pem.encode() if isinstance(pem, str) else pem)
    if not isinstance(key, Ed25519PublicKey):
        raise AgentTokenError("agent verification key must be Ed25519")
    return key


@dataclass
class AgentTokenIssuer:
    """Mints and caches agent tokens; a cached token is reused until 60 s before expiry."""

    private_key_pem: bytes | str
    ttl_seconds: int = DEFAULT_TTL_SECONDS
    _key: Ed25519PrivateKey = field(init=False, repr=False)
    _cache: dict[tuple[str, str, str, tuple[str, ...]], tuple[str, int]] = field(
        init=False, default_factory=dict, repr=False
    )

    def __post_init__(self) -> None:
        self._key = _load_private(self.private_key_pem)

    def mint(
        self,
        *,
        agent_id: str,
        tenant_id: UUID | str,
        workflow_id: UUID | str | None,
        scopes: list[str],
    ) -> str:
        cache_key = (agent_id, str(tenant_id), str(workflow_id), tuple(sorted(scopes)))
        now = int(time.time())
        cached = self._cache.get(cache_key)
        if cached and cached[1] - now > 60:
            return cached[0]
        exp = now + self.ttl_seconds
        claims: dict[str, Any] = {
            "iss": ISSUER,
            "aud": AUDIENCE,
            "sub": agent_id,
            "tenant": str(tenant_id),
            "wf": str(workflow_id) if workflow_id else None,
            "scopes": sorted(scopes),
            "iat": now,
            "exp": exp,
            "jti": uuid.uuid4().hex,
        }
        token = jwt.encode(claims, self._key, algorithm=ALGORITHM)
        self._cache[cache_key] = (token, exp)
        return token


class AgentTokenVerifier:
    def __init__(self, public_key_pem: bytes | str, *, leeway_seconds: int = 5) -> None:
        self._key = _load_public(public_key_pem)
        self.leeway = leeway_seconds

    def verify(self, token: str | None, *, tool: str) -> AgentClaims:
        if not token:
            raise AgentTokenError("missing agent token")
        try:
            claims = jwt.decode(
                token,
                self._key,
                algorithms=[ALGORITHM],
                audience=AUDIENCE,
                issuer=ISSUER,
                leeway=self.leeway,
                options={"require": ["exp", "iat", "sub", "aud", "iss", "jti"]},
            )
            tenant = UUID(str(claims["tenant"]))
            wf = UUID(str(claims["wf"])) if claims.get("wf") else None
            scopes = frozenset(str(s) for s in claims.get("scopes") or [])
        except (jwt.PyJWTError, KeyError, ValueError, TypeError) as exc:
            raise AgentTokenError(f"invalid agent token: {exc}") from exc
        result = AgentClaims(
            agent_id=str(claims["sub"]),
            tenant_id=tenant,
            workflow_id=wf,
            scopes=scopes,
            token_id=str(claims["jti"]),
            expires_at=int(claims["exp"]),
        )
        if not result.allows(tool):
            raise AgentTokenError(f"agent {result.agent_id} is not scoped for {tool}")
        return result


def load_key_file(path: str | os.PathLike[str]) -> bytes:
    return Path(path).read_bytes()


def write_keypair(directory: Path, *, overwrite: bool = False) -> bool:
    """Write a dev key pair into ``directory``; returns False if one already exists."""
    private_path, public_path = directory / PRIVATE_KEY_FILE, directory / PUBLIC_KEY_FILE
    if private_path.exists() and public_path.exists() and not overwrite:
        return False
    directory.mkdir(parents=True, exist_ok=True)
    private_pem, public_pem = generate_keypair()
    private_path.write_bytes(private_pem)
    private_path.chmod(0o600)
    public_path.write_bytes(public_pem)
    public_path.chmod(0o644)
    return True


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m aboa_common.agent_identity")
    sub = parser.add_subparsers(dest="cmd", required=True)
    keygen = sub.add_parser("keygen", help="write a dev Ed25519 key pair")
    keygen.add_argument("directory", type=Path)
    keygen.add_argument("--public-dir", type=Path, help="also copy the public key here")
    keygen.add_argument("--overwrite", action="store_true")
    args = parser.parse_args(argv)
    created = write_keypair(args.directory, overwrite=args.overwrite)
    if args.public_dir:
        args.public_dir.mkdir(parents=True, exist_ok=True)
        target = args.public_dir / PUBLIC_KEY_FILE
        target.write_bytes((args.directory / PUBLIC_KEY_FILE).read_bytes())
        target.chmod(0o644)
    print("created key pair" if created else "key pair already present")


if __name__ == "__main__":  # pragma: no cover
    main()
