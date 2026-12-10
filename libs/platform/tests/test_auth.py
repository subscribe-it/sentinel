"""Tests for sentinel_platform.auth: JWKS cache, token verification and FastAPI dependencies."""

import base64
import hashlib
import hmac
import json
import time
from typing import Annotated, Any
from uuid import UUID

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, padding, rsa
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from sentinel_platform.auth import (
    AuthConfig,
    Authenticator,
    JwksCache,
    Principal,
    authenticate_dependency,
    require_roles,
)
from sentinel_platform.errors import Unauthorized, setup_error_handlers

ISSUER = "https://idp.example/realms/sentinel"
AUDIENCE = "sentinel-api"
JWKS_URL = "https://idp.example/realms/sentinel/certs"
TENANT = "11111111-1111-1111-1111-111111111111"


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _rsa_pair() -> tuple[Any, dict[str, Any]]:
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return private, jwt.algorithms.RSAAlgorithm.to_jwk(private.public_key(), as_dict=True)


PRIVATE, PUBLIC_JWK = _rsa_pair()
OTHER_PRIVATE, OTHER_PUBLIC_JWK = _rsa_pair()
EC_PRIVATE = ec.generate_private_key(ec.SECP256R1())
EC_JWK = jwt.algorithms.ECAlgorithm.to_jwk(EC_PRIVATE.public_key(), as_dict=True)


def _jwk(base: dict[str, Any], kid: str, **extra: Any) -> dict[str, Any]:
    return {**base, "kid": kid, "use": "sig", **extra}


JWKS = {
    "keys": [
        _jwk(PUBLIC_JWK, "rsa-1", alg="RS256"),
        _jwk(EC_JWK, "ec-1", alg="ES256"),
        {"kty": "oct", "kid": "oct-1", "k": _b64(b"secret")},
    ]
}


def _claims(**override: Any) -> dict[str, Any]:
    now = int(time.time())
    claims: dict[str, Any] = {
        "iss": ISSUER,
        "aud": AUDIENCE,
        "sub": "user-1",
        "iat": now,
        "exp": now + 300,
        "tenant_id": TENANT,
        "email": "a@example.com",
        "preferred_username": "alice",
        "realm_access": {"roles": ["viewer", "admin"]},
    }
    claims.update(override)
    return {k: v for k, v in claims.items() if v is not None}


def _token(
    claims: dict[str, Any] | None = None,
    key: Any = PRIVATE,
    alg: str = "RS256",
    kid: str | None = "rsa-1",
) -> str:
    headers = {"kid": kid} if kid is not None else {}
    return jwt.encode(claims or _claims(), key, algorithm=alg, headers=headers)


def _signed_raw(claims: dict[str, Any]) -> str:
    """RS256 token with a valid signature but arbitrary (possibly mistyped) claims."""
    header = {"alg": "RS256", "typ": "JWT", "kid": "rsa-1"}
    signing_input = f"{_b64(json.dumps(header).encode())}.{_b64(json.dumps(claims).encode())}"
    signature = PRIVATE.sign(signing_input.encode(), padding.PKCS1v15(), hashes.SHA256())
    return f"{signing_input}.{_b64(signature)}"


def _forged(header: dict[str, Any], claims: dict[str, Any], signature: bytes = b"") -> str:
    return ".".join(
        [_b64(json.dumps(header).encode()), _b64(json.dumps(claims).encode()), _b64(signature)]
    )


class FakeIdp:
    def __init__(self, jwks: dict[str, Any] | None = None) -> None:
        self.jwks = jwks if jwks is not None else JWKS
        self.calls = 0
        self.down = False

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.calls += 1
        if self.down:
            return httpx.Response(503)
        return httpx.Response(200, json=self.jwks)


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def _setup(
    idp: FakeIdp | None = None, clock: Clock | None = None, **config: Any
) -> tuple[Authenticator, FakeIdp, Clock]:
    idp = idp or FakeIdp()
    clock = clock or Clock()
    cfg = AuthConfig(issuer=ISSUER, audience=AUDIENCE, jwks_url=JWKS_URL, **config)
    client = httpx.AsyncClient(transport=httpx.MockTransport(idp))
    return Authenticator(cfg, JwksCache(cfg, client=client, clock=clock)), idp, clock


# --- 1. happy path ---------------------------------------------------------------------------


async def test_valid_token_gives_principal() -> None:
    auth, _, _ = _setup()
    principal = await auth.verify(_token())
    assert principal == Principal(
        subject="user-1",
        tenant_id=UUID(TENANT),
        roles=frozenset({"viewer", "admin"}),
        email="a@example.com",
        is_service=False,
    )


async def test_service_account_and_es256() -> None:
    auth, _, _ = _setup()
    claims = _claims(preferred_username="service-account-scanner", realm_access=None, email=None)
    principal = await auth.verify(_token(claims, key=EC_PRIVATE, alg="ES256", kid="ec-1"))
    assert principal.is_service
    assert principal.roles == frozenset()
    assert principal.email is None


# --- 2. rejections ---------------------------------------------------------------------------

_NOW = int(time.time())


def _bad_tokens() -> dict[str, str]:
    public_pem = PRIVATE.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    hs_header = {"alg": "HS256", "typ": "JWT", "kid": "rsa-1"}
    signing_input = f"{_b64(json.dumps(hs_header).encode())}.{_b64(json.dumps(_claims()).encode())}"
    hs_sig = hmac.new(public_pem, signing_input.encode(), hashlib.sha256).digest()
    oct_header = {"alg": "HS256", "kid": "oct-1"}
    return {
        "expired": _token(_claims(exp=_NOW - 3600, iat=_NOW - 7200)),
        "nbf_future": _token(_claims(nbf=_NOW + 3600)),
        "wrong_iss": _token(_claims(iss="https://evil.example")),
        "wrong_aud": _token(_claims(aud="other-api")),
        "missing_aud": _token(_claims(aud=None)),
        "missing_exp": _token(_claims(exp=None)),
        "missing_sub": _token(_claims(sub=None)),
        "bad_signature": _token(key=OTHER_PRIVATE),
        "alg_none": _forged({"alg": "none", "kid": "rsa-1"}, _claims()),
        "alg_None_case": _forged({"alg": "None", "kid": "rsa-1"}, _claims()),
        "hs256_with_public_key": f"{signing_input}.{_b64(hs_sig)}",
        "hs256_with_oct_key": _forged(oct_header, _claims(), b"x"),
        "missing_tenant": _token(_claims(tenant_id=None)),
        "non_uuid_tenant": _token(_claims(tenant_id="not-a-uuid")),
        "list_tenant": _token(_claims(tenant_id=[TENANT])),
        "missing_kid": _token(kid=None),
        "unknown_kid": _token(kid="nope"),
        "kty_mismatch": _token(kid="ec-1"),  # RS256 header, EC key
        "alg_mismatch_pinned": _token(key=EC_PRIVATE, alg="ES256", kid="rsa-1"),
        "not_allowlisted_alg": _token(alg="RS512"),
        "iat_future": _token(_claims(iat=_NOW + 3600)),
        "sub_int": _signed_raw(_claims(sub=123)),
        "sub_list": _signed_raw(_claims(sub=["user-1"])),
        "exp_str": _signed_raw(_claims(exp="soon")),
        "exp_dict": _signed_raw(_claims(exp={"a": 1})),
        "nbf_str": _signed_raw(_claims(nbf="x")),
        "nbf_list": _signed_raw(_claims(nbf=[1])),
        "iss_int": _signed_raw(_claims(iss=123)),
        "iss_dict": _signed_raw(_claims(iss={"a": 1})),
        "aud_int": _signed_raw(_claims(aud=123)),
        "aud_dict": _signed_raw(_claims(aud={"a": 1})),
        "tenant_int": _signed_raw(_claims(tenant_id=5)),
        "tenant_bool": _signed_raw(_claims(tenant_id=True)),
        "tenant_dict": _signed_raw(_claims(tenant_id={"a": TENANT})),
    }


@pytest.mark.parametrize("name", list(_bad_tokens()))
async def test_bad_tokens_rejected(name: str) -> None:
    auth, _, _ = _setup()
    with pytest.raises(Unauthorized) as info:
        await auth.verify(_bad_tokens()[name])
    assert str(info.value) == ""  # generic: no library error text


@pytest.mark.parametrize(
    "garbage",
    [
        "",
        " ",
        "a",
        "a.b",
        "a.b.c",
        "...",
        "\x00\x00",
        "e30.e30.e30",
        "ü" * 50,
        "a" * 100_000,
        _b64(b'{"alg": 1}') + ".e30.x",
        _b64(b"[]") + ".e30.x",
        _b64(b'{"alg":"RS256","kid":5}') + ".e30.x",
    ],
)
async def test_garbage_never_raises_anything_but_unauthorized(garbage: str) -> None:
    auth, _, _ = _setup()
    with pytest.raises(Unauthorized):
        await auth.verify(garbage)


def _app(auth: Authenticator) -> FastAPI:
    app = FastAPI()
    setup_error_handlers(app)
    authenticate = authenticate_dependency(auth)

    admin_only = require_roles("admin", authenticate=authenticate)

    @app.get("/me")
    async def me(principal: Annotated[Principal, Depends(authenticate)]) -> dict[str, str]:
        return {"sub": principal.subject, "tenant": str(principal.tenant_id)}

    @app.get("/admin")
    async def admin(
        principal: Annotated[Principal, Depends(admin_only)],
    ) -> dict[str, str]:
        return {"sub": principal.subject}

    return app


def _assert_401(response: httpx.Response) -> None:
    assert response.status_code == 401
    assert response.headers["content-type"].startswith("application/problem+json")
    assert response.headers["www-authenticate"] == "Bearer"
    assert response.json() == {
        "type": "about:blank",
        "title": "Unauthorized",
        "status": 401,
        "instance": response.request.url.path,
    }


@pytest.mark.parametrize("name", list(_bad_tokens()))
def test_http_401_problem_json(name: str) -> None:
    auth, _, _ = _setup()
    with TestClient(_app(auth)) as client:
        _assert_401(client.get("/me", headers={"Authorization": f"Bearer {_bad_tokens()[name]}"}))


@pytest.mark.parametrize(
    "header", [None, "", "Bearer", "Bearer ", "Basic abc", "Bearer a b", "abc", "Token x"]
)
def test_http_missing_or_malformed_header(header: str | None) -> None:
    auth, _, _ = _setup()
    headers = {} if header is None else {"Authorization": header}
    with TestClient(_app(auth)) as client:
        _assert_401(client.get("/me", headers=headers))


def test_http_scheme_case_insensitive() -> None:
    auth, _, _ = _setup()
    with TestClient(_app(auth)) as client:
        response = client.get("/me", headers={"Authorization": f"bEaReR {_token()}"})
    assert response.status_code == 200
    assert response.json() == {"sub": "user-1", "tenant": TENANT}


# --- 3. JWKS caching -------------------------------------------------------------------------


async def test_jwks_fetched_once_for_many_verifications() -> None:
    auth, idp, _ = _setup()
    for _ in range(10):
        await auth.verify(_token())
    assert idp.calls == 1


async def test_unknown_kid_refetches_once_per_30s() -> None:
    auth, idp, clock = _setup()
    await auth.verify(_token())
    assert idp.calls == 1
    with pytest.raises(Unauthorized):
        await auth.verify(_token(kid="unknown-1"))
    assert idp.calls == 2
    with pytest.raises(Unauthorized):
        await auth.verify(_token(kid="unknown-2"))
    assert idp.calls == 2
    clock.now += 31
    with pytest.raises(Unauthorized):
        await auth.verify(_token(kid="unknown-3"))
    assert idp.calls == 3


async def test_rotated_key_picked_up_by_single_refetch() -> None:
    idp = FakeIdp({"keys": [_jwk(OTHER_PUBLIC_JWK, "old")]})
    auth, _, clock = _setup(idp)
    with pytest.raises(Unauthorized):
        await auth.verify(_token())
    idp.jwks = JWKS
    clock.now += 31
    assert (await auth.verify(_token())).subject == "user-1"


async def test_cache_expires_after_ttl() -> None:
    auth, idp, clock = _setup(cache_seconds=100)
    await auth.verify(_token())
    clock.now += 101
    await auth.verify(_token())
    assert idp.calls == 2


# --- 4. availability -------------------------------------------------------------------------


async def test_idp_down_with_warm_cache_keeps_working() -> None:
    auth, idp, clock = _setup(cache_seconds=100)
    await auth.verify(_token())
    idp.down = True
    clock.now += 500  # cache expired, refresh fails
    assert (await auth.verify(_token())).subject == "user-1"
    with pytest.raises(Unauthorized):
        await auth.verify(_token(kid="unknown"))


async def test_idp_down_with_cold_cache_is_unauthorized_and_backs_off() -> None:
    auth, idp, clock = _setup()
    idp.down = True
    for _ in range(3):
        with pytest.raises(Unauthorized):
            await auth.verify(_token())
    assert idp.calls == 1  # failure back-off protects the IdP
    idp.down = False
    clock.now += 31
    assert (await auth.verify(_token())).subject == "user-1"


@pytest.mark.parametrize(
    "body", [b"not json", b'{"keys": "x"}', b'{"keys": []}', b"[]", b'{"keys":[{"kty":"RSA"}]}']
)
async def test_malformed_jwks_is_unauthorized_not_500(body: bytes) -> None:
    cfg = AuthConfig(issuer=ISSUER, audience=AUDIENCE, jwks_url=JWKS_URL)
    client = httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: httpx.Response(200, content=body))
    )
    auth = Authenticator(cfg, JwksCache(cfg, client=client))
    with pytest.raises(Unauthorized):
        await auth.verify(_token())


async def test_network_error_is_unauthorized() -> None:
    def boom(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down")

    cfg = AuthConfig(issuer=ISSUER, audience=AUDIENCE, jwks_url=JWKS_URL)
    cache = JwksCache(cfg, client=httpx.AsyncClient(transport=httpx.MockTransport(boom)))
    with pytest.raises(Unauthorized):
        await Authenticator(cfg, cache).verify(_token())


async def test_concurrent_requests_share_one_fetch() -> None:
    import asyncio

    auth, idp, _ = _setup()
    results = await asyncio.gather(*(auth.verify(_token()) for _ in range(20)))
    assert len(results) == 20
    assert idp.calls == 1


# --- 5. authorization ------------------------------------------------------------------------


def test_require_roles_403_and_200() -> None:
    auth, _, _ = _setup()
    with TestClient(_app(auth)) as client:
        no_role = _token(_claims(realm_access={"roles": ["viewer"]}))
        denied = client.get("/admin", headers={"Authorization": f"Bearer {no_role}"})
        assert denied.status_code == 403
        assert denied.headers["content-type"].startswith("application/problem+json")
        assert denied.json()["title"] == "Forbidden"
        ok = client.get("/admin", headers={"Authorization": f"Bearer {_token()}"})
        assert ok.status_code == 200
        _assert_401(client.get("/admin"))


def test_require_roles_needs_a_role() -> None:
    auth, _, _ = _setup()
    with pytest.raises(ValueError):
        require_roles(authenticate=authenticate_dependency(auth))


# --- 6. auth_off -----------------------------------------------------------------------------


def test_auth_off_returns_local_principal_without_header() -> None:
    auth, idp, _ = _setup(auth_off=True)
    with TestClient(_app(auth)) as client:
        response = client.get("/me")
        assert response.status_code == 200
        assert response.json() == {
            "sub": "local-dev",
            "tenant": "00000000-0000-0000-0000-000000000001",
        }
        assert client.get("/admin").status_code == 200
    assert idp.calls == 0


# --- review fixes ----------------------------------------------------------------------------


async def test_known_kid_does_not_wait_for_slow_failing_refresh() -> None:
    import asyncio

    started = asyncio.Event()
    state = {"slow": False}

    async def handler(request: httpx.Request) -> httpx.Response:
        if state["slow"]:
            started.set()
            await asyncio.sleep(0.4)
            return httpx.Response(503)
        return httpx.Response(200, json=JWKS)

    cfg = AuthConfig(issuer=ISSUER, audience=AUDIENCE, jwks_url=JWKS_URL, cache_seconds=100)
    clock = Clock()
    cache = JwksCache(
        cfg, client=httpx.AsyncClient(transport=httpx.MockTransport(handler)), clock=clock
    )
    auth = Authenticator(cfg, cache)
    await auth.verify(_token())
    state["slow"] = True
    clock.now += 500  # TTL expired
    refresher = asyncio.create_task(auth.verify(_token()))
    await started.wait()
    principal = await asyncio.wait_for(auth.verify(_token()), timeout=0.1)
    assert principal.subject == "user-1"
    assert (await refresher).subject == "user-1"


async def test_jwks_redirect_is_not_followed() -> None:
    attacker = {"keys": [_jwk(OTHER_PUBLIC_JWK, "rsa-1", alg="RS256")]}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "idp.example":
            return httpx.Response(302, headers={"Location": "https://evil.example/jwks"})
        return httpx.Response(200, json=attacker)

    cfg = AuthConfig(issuer=ISSUER, audience=AUDIENCE, jwks_url=JWKS_URL)
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler), follow_redirects=True)
    auth = Authenticator(cfg, JwksCache(cfg, client=client))
    with pytest.raises(Unauthorized):
        await auth.verify(_token(key=OTHER_PRIVATE))


async def test_jwk_alg_pin() -> None:
    jwks = {"keys": [_jwk(PUBLIC_JWK, "rsa-1", alg="RS256"), _jwk(PUBLIC_JWK, "rsa-free")]}
    auth, _, _ = _setup(FakeIdp(jwks), algorithms=("RS256", "PS256"))
    with pytest.raises(Unauthorized):
        await auth.verify(_token(alg="PS256", kid="rsa-1"))
    assert (await auth.verify(_token(alg="RS256", kid="rsa-1"))).subject == "user-1"
    assert (await auth.verify(_token(alg="PS256", kid="rsa-free"))).subject == "user-1"


@pytest.mark.parametrize("roles", ["admin", {"admin": True}, 5, [["admin"]], None])
def test_malformed_roles_claim_gives_403_not_500(roles: Any) -> None:
    auth, _, _ = _setup()
    token = _token(_claims(realm_access={"roles": roles}))
    with TestClient(_app(auth)) as client:
        assert client.get("/admin", headers={"Authorization": f"Bearer {token}"}).status_code == 403


@pytest.mark.parametrize("realm_access", ["admin", ["admin"], 1])
def test_malformed_realm_access_gives_403(realm_access: Any) -> None:
    auth, _, _ = _setup()
    token = _token(_claims(realm_access=realm_access))
    with TestClient(_app(auth)) as client:
        assert client.get("/admin", headers={"Authorization": f"Bearer {token}"}).status_code == 403


async def test_max_staleness() -> None:
    auth, idp, clock = _setup(cache_seconds=100, max_stale_seconds=200)
    await auth.verify(_token())
    idp.down = True
    clock.now += 250
    assert (await auth.verify(_token())).subject == "user-1"
    clock.now += 100  # 350 s old >= 300 s limit
    with pytest.raises(Unauthorized):
        await auth.verify(_token())


@pytest.mark.parametrize(
    "overrides",
    [
        {"cache_seconds": 0},
        {"max_stale_seconds": -1},
        {"leeway_s": -1},
        {"leeway_s": 301},
        {"algorithms": ()},
        {"algorithms": ("none",)},
        {"algorithms": ("RS256", "HS256")},
        {"algorithms": ("hs512",)},
    ],
)
def test_config_validation(overrides: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        AuthConfig(issuer=ISSUER, audience=AUDIENCE, jwks_url=JWKS_URL, **overrides)
