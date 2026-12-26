import time
import uuid
from pathlib import Path

import jwt
import pytest

from aboa_common import agent_identity as ai
from aboa_testing.identity import test_keys


def test_mint_and_verify_round_trip() -> None:
    keys = test_keys()
    tenant, wf = uuid.uuid4(), uuid.uuid4()
    token = keys.issuer().mint(
        agent_id="agent:crm", tenant_id=tenant, workflow_id=wf, scopes=["crm.upsert", "crm.get"]
    )
    claims = keys.verifier().verify(token, tool="crm.upsert")
    assert claims.agent_id == "agent:crm"
    assert claims.tenant_id == tenant
    assert claims.workflow_id == wf
    assert claims.scopes == {"crm.upsert", "crm.get"}


def test_tokens_are_cached_until_near_expiry() -> None:
    issuer = test_keys().issuer()
    kw = {"agent_id": "a", "tenant_id": uuid.uuid4(), "workflow_id": None, "scopes": ["x"]}
    assert issuer.mint(**kw) == issuer.mint(**kw)  # type: ignore[arg-type]
    short = test_keys().issuer(ttl_seconds=30)  # under the 60 s refresh margin: always fresh
    assert short.mint(**kw) != short.mint(**kw)  # type: ignore[arg-type]


def test_scope_is_enforced() -> None:
    keys = test_keys()
    token = keys.token(["kb.search"])
    with pytest.raises(ai.AgentTokenError, match=r"not scoped for crm\.upsert"):
        keys.verifier().verify(token, tool="crm.upsert")


def test_missing_expired_and_foreign_tokens_are_rejected() -> None:
    keys = test_keys()
    verifier = keys.verifier()
    with pytest.raises(ai.AgentTokenError, match="missing"):
        verifier.verify(None, tool="x")
    expired = jwt.encode(
        {
            "iss": ai.ISSUER,
            "aud": ai.AUDIENCE,
            "sub": "agent:x",
            "tenant": str(uuid.uuid4()),
            "scopes": ["x"],
            "iat": int(time.time()) - 600,
            "exp": int(time.time()) - 300,
            "jti": "j",
        },
        ai._load_private(keys.private_pem),
        algorithm="EdDSA",
    )
    with pytest.raises(ai.AgentTokenError, match="invalid"):
        verifier.verify(expired, tool="x")
    other_private, _ = ai.generate_keypair()
    forged = ai.AgentTokenIssuer(other_private).mint(
        agent_id="agent:x", tenant_id=uuid.uuid4(), workflow_id=None, scopes=["x"]
    )
    with pytest.raises(ai.AgentTokenError, match="invalid"):
        verifier.verify(forged, tool="x")
    hs = jwt.encode({"sub": "x"}, "secret-secret-secret-secret-secret!", algorithm="HS256")
    with pytest.raises(ai.AgentTokenError):
        verifier.verify(hs, tool="x")


def test_wrong_key_types_are_rejected() -> None:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    key = ec.generate_private_key(ec.SECP256R1())
    pem = key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    )
    pub = key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    with pytest.raises(ai.AgentTokenError):
        ai.AgentTokenIssuer(pem)
    with pytest.raises(ai.AgentTokenError):
        ai.AgentTokenVerifier(pub)


def test_keygen_cli(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    private_dir, public_dir = tmp_path / "private", tmp_path / "public"
    ai.main(["keygen", str(private_dir), "--public-dir", str(public_dir)])
    assert "created" in capsys.readouterr().out
    assert (private_dir / ai.PRIVATE_KEY_FILE).stat().st_mode & 0o777 == 0o600
    ai.main(["keygen", str(private_dir)])
    assert "already present" in capsys.readouterr().out
    issuer = ai.AgentTokenIssuer(ai.load_key_file(private_dir / ai.PRIVATE_KEY_FILE))
    verifier = ai.AgentTokenVerifier(ai.load_key_file(public_dir / ai.PUBLIC_KEY_FILE))
    token = issuer.mint(agent_id="a", tenant_id=uuid.uuid4(), workflow_id=None, scopes=["t"])
    assert verifier.verify(token, tool="t").agent_id == "a"
