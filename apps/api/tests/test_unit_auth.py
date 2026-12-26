import time
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from aboa_api.auth.rbac import Principal, Role
from aboa_api.auth.tokens import InvalidToken, TokenVerifier, verified_email
from aboa_api.config import ApiSettings

from .conftest import make_settings


def principal(*roles: str) -> Principal:
    return Principal(uuid4(), uuid4(), "x@y.z", None, frozenset(roles))


@pytest.mark.parametrize(
    ("roles", "required", "expected"),
    [
        (("viewer",), Role.VIEWER, True),
        (("viewer",), Role.REP, False),
        (("rep",), Role.VIEWER, True),
        (("approver",), Role.REP, True),
        (("rep",), Role.APPROVER, False),
        (("admin",), Role.SECURITY_AUDITOR, True),
        (("admin",), Role.PLATFORM_ENGINEER, True),
        (("approver",), Role.PLATFORM_ENGINEER, False),
        (("platform_engineer",), Role.REP, False),
        (("security_auditor",), Role.SECURITY_AUDITOR, True),
        ((), Role.VIEWER, False),
    ],
)
def test_role_checks(roles: tuple[str, ...], required: Role, expected: bool) -> None:
    assert principal(*roles).has(required) is expected


def test_dev_token_roundtrip() -> None:
    v = TokenVerifier(make_settings())
    token, ttl = v.issue_dev_token("Rep@Example.com")
    claims = v.verify(token)
    assert claims["sub"] == "dev:rep@example.com"
    assert verified_email(claims) == "rep@example.com"
    assert ttl == 8 * 3600


def test_dev_token_rejects_wrong_secret_and_expiry() -> None:
    v = TokenVerifier(make_settings())
    forged = jwt.encode(
        {"iss": "aboa-dev", "aud": "aboa-api", "sub": "dev:x", "exp": time.time() + 60},
        "a-different-secret-of-sufficient-length!!",
        algorithm="HS256",
    )
    with pytest.raises(InvalidToken):
        v.verify(forged)
    expired = jwt.encode(
        {"iss": "aboa-dev", "aud": "aboa-api", "sub": "dev:x", "exp": time.time() - 5},
        v.settings.dev_jwt_secret,
        algorithm="HS256",
    )
    with pytest.raises(InvalidToken):
        v.verify(expired)


def test_alg_none_rejected() -> None:
    v = TokenVerifier(make_settings())
    unsigned = jwt.encode(
        {"iss": "aboa-dev", "aud": "aboa-api", "sub": "dev:x", "exp": time.time() + 60},
        key=None,
        algorithm="none",
    )
    with pytest.raises(InvalidToken):
        v.verify(unsigned)


class _FakeJwks:
    def __init__(self, key: Any) -> None:
        self._key = key

    def get_signing_key_from_jwt(self, _token: str) -> Any:
        return type("K", (), {"key": self._key})()


def _oidc_settings() -> ApiSettings:
    return ApiSettings(
        environment="prod",
        auth_mode="oidc",
        oidc_issuer="https://idp.example.com/",
        oidc_audience="aboa",
    )


def test_oidc_token_verified_against_jwks() -> None:
    priv = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    v = TokenVerifier(_oidc_settings(), jwks_client=_FakeJwks(priv.public_key()))  # type: ignore[arg-type]
    now = datetime.now(UTC)
    claims = {
        "iss": "https://idp.example.com/",
        "aud": "aboa",
        "sub": "idp|123",
        "email": "a@b.c",
        "email_verified": False,
        "iat": now,
        "exp": now + timedelta(minutes=5),
    }
    out = v.verify(jwt.encode(claims, priv, algorithm="RS256"))
    assert out["sub"] == "idp|123"
    assert verified_email(out) is None  # unverified email is never trusted for binding

    with pytest.raises(InvalidToken):
        v.verify(jwt.encode({**claims, "aud": "someone-else"}, priv, algorithm="RS256"))
    other = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    with pytest.raises(InvalidToken):
        v.verify(jwt.encode(claims, other, algorithm="RS256"))
    with pytest.raises(InvalidToken):
        v.issue_dev_token("a@b.c")


def test_dev_auth_forbidden_outside_dev() -> None:
    with pytest.raises(ValueError, match="only allowed when ENVIRONMENT=dev"):
        ApiSettings(environment="prod", auth_mode="dev", dev_jwt_secret="x" * 40)


def test_short_dev_secret_rejected_and_oidc_requires_issuer() -> None:
    with pytest.raises(ValueError, match="at least 32"):
        ApiSettings(environment="dev", auth_mode="dev", dev_jwt_secret="short")
    with pytest.raises(ValueError, match="requires OIDC_ISSUER"):
        ApiSettings(environment="prod", auth_mode="oidc")


def test_ephemeral_dev_secret_generated_and_jwks_default() -> None:
    assert len(ApiSettings(environment="dev", auth_mode="dev").dev_jwt_secret) >= 32
    assert _oidc_settings().jwks_url == "https://idp.example.com/.well-known/jwks.json"
