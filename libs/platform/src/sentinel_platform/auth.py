"""Keycloak JWT verification (JWKS cache) and FastAPI authentication/authorization dependencies.

Security model:
- The signing algorithm comes from configuration (allowlist), never from trust in the token:
  the header ``alg`` must be in the allowlist *before* any key is looked up, and the JWKS key
  chosen by ``kid`` must have a key type that fits that algorithm (no RS256-vs-HS256 confusion).
- Signature, ``exp``, ``nbf``, ``iat``, ``iss`` and ``aud`` are verified; ``exp``, ``iss``,
  ``aud`` and ``sub`` are required.
- The tenant comes only from the signed ``tenant_id`` claim.
- Every failure surfaces as the same generic ``Unauthorized`` (no library text, no token data).
"""

import asyncio
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Annotated, Any
from uuid import UUID

import httpx
import jwt
from fastapi import Depends, Header

from sentinel_platform.errors import Forbidden, Unauthorized

_FETCH_TIMEOUT_S = 5.0
_KID_REFETCH_MIN_INTERVAL_S = 30.0
_MAX_TOKEN_LENGTH = 16_384
_SERVICE_PREFIX = "service-account-"
_LOCAL_TENANT = UUID("00000000-0000-0000-0000-000000000001")

# JWK key type -> JWS algorithm families it may verify. Symmetric ("oct") keys are never usable.
_KTY_ALGORITHMS: dict[str, frozenset[str]] = {
    "RSA": frozenset({"RS256", "RS384", "RS512", "PS256", "PS384", "PS512"}),
    "EC": frozenset({"ES256", "ES384", "ES512", "ES256K"}),
    "OKP": frozenset({"EdDSA"}),
}


@dataclass(frozen=True)
class AuthConfig:
    issuer: str
    audience: str
    jwks_url: str
    cache_seconds: int = 300
    algorithms: tuple[str, ...] = ("RS256", "ES256")
    auth_off: bool = False
    leeway_s: int = 30


@dataclass(frozen=True)
class Principal:
    subject: str
    tenant_id: UUID
    roles: frozenset[str]
    email: str | None
    is_service: bool


LOCAL_PRINCIPAL = Principal(
    subject="local-dev",
    tenant_id=_LOCAL_TENANT,
    roles=frozenset({"admin"}),
    email=None,
    is_service=False,
)


@dataclass(frozen=True)
class SigningKey:
    """A usable public key from the JWKS."""

    key: Any
    kty: str
    alg: str | None  # algorithm pinned in the JWK itself, if any


def _parse_jwks(payload: object) -> dict[str, SigningKey]:
    if not isinstance(payload, dict) or not isinstance(payload.get("keys"), list):
        raise ValueError("invalid JWKS")
    keys: dict[str, SigningKey] = {}
    for raw in payload["keys"]:
        if not isinstance(raw, dict):
            continue
        kid, kty, alg = raw.get("kid"), raw.get("kty"), raw.get("alg")
        if not isinstance(kid, str) or not kid or kty not in _KTY_ALGORITHMS:
            continue
        if raw.get("use") not in (None, "sig"):
            continue
        if alg is not None and not isinstance(alg, str):
            continue
        try:
            jwk = jwt.PyJWK(raw)
        except Exception:  # noqa: S112 - unusable key (e.g. encryption-only): skip it
            continue
        keys[kid] = SigningKey(key=jwk.key, kty=kty, alg=alg)
    if not keys:
        raise ValueError("JWKS has no usable signing keys")
    return keys


class JwksCache:
    """Caches the JWKS; protects the identity provider against kid-flooding.

    - Keys are cached for ``cache_seconds``.
    - An unknown ``kid`` triggers at most one refetch per 30 s.
    - If a refresh fails, a warm cache keeps serving; a cold cache yields ``Unauthorized``.
    """

    def __init__(
        self,
        config: AuthConfig,
        client: httpx.AsyncClient | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._config = config
        self._client = client
        self._clock = clock
        self._lock = asyncio.Lock()
        self._keys: dict[str, SigningKey] = {}
        self._loaded = False
        self._fetched_at = 0.0
        self._last_kid_refetch: float | None = None
        self._last_failure: float | None = None

    def _fresh(self, now: float) -> bool:
        return self._loaded and now - self._fetched_at < self._config.cache_seconds

    async def _fetch(self) -> dict[str, SigningKey]:
        async with asyncio.timeout(_FETCH_TIMEOUT_S * 2):
            if self._client is not None:
                response = await self._client.get(self._config.jwks_url, timeout=_FETCH_TIMEOUT_S)
            else:
                async with httpx.AsyncClient(timeout=_FETCH_TIMEOUT_S) as client:
                    response = await client.get(self._config.jwks_url)
        response.raise_for_status()
        return _parse_jwks(response.json())

    async def get_key(self, kid: str) -> SigningKey:
        """Return the signing key for ``kid`` or raise ``Unauthorized``."""
        now = self._clock()
        if self._fresh(now) and kid in self._keys:
            return self._keys[kid]
        async with self._lock:
            now = self._clock()
            if self._fresh(now) and kid in self._keys:
                return self._keys[kid]
            await self._refresh_if_allowed(kid, now)
        key = self._keys.get(kid)
        if key is None:
            raise Unauthorized
        return key

    async def _refresh_if_allowed(self, kid: str, now: float) -> None:
        if (
            self._last_failure is not None
            and now - self._last_failure < _KID_REFETCH_MIN_INTERVAL_S
        ):
            return  # identity provider recently failed: do not hammer it
        if not self._loaded or not self._fresh(now):
            pass  # cold or expired cache: refresh
        elif kid in self._keys:
            return
        else:  # warm cache, unknown kid: rate-limited refetch
            last = self._last_kid_refetch
            if last is not None and now - last < _KID_REFETCH_MIN_INTERVAL_S:
                return
            self._last_kid_refetch = now
        try:
            keys = await self._fetch()
        except Exception:  # network, HTTP, JSON, timeout: keep serving any warm cache
            self._last_failure = now
            return
        self._keys = keys
        self._loaded = True
        self._fetched_at = now
        self._last_failure = None


def _key_matches(key: SigningKey, alg: str) -> bool:
    if alg not in _KTY_ALGORITHMS.get(key.kty, frozenset()):
        return False
    return key.alg is None or key.alg == alg


class Authenticator:
    def __init__(self, config: AuthConfig, jwks: JwksCache | None = None) -> None:
        self.config = config
        self._jwks = jwks or JwksCache(config)

    async def verify(self, token: str) -> Principal:
        """Verify a bearer token and return the principal; any failure raises ``Unauthorized``."""
        try:
            return await self._verify(token)
        except Unauthorized:
            raise
        except Exception:
            raise Unauthorized from None

    async def _verify(self, token: str) -> Principal:
        if not isinstance(token, str) or not token or len(token) > _MAX_TOKEN_LENGTH:
            raise Unauthorized
        header = jwt.get_unverified_header(token)
        alg, kid = header.get("alg"), header.get("kid")
        # Allowlist first: "none", HS* and anything unexpected stop here, before any key is used.
        if not isinstance(alg, str) or alg not in self.config.algorithms:
            raise Unauthorized
        if not isinstance(kid, str) or not kid:
            raise Unauthorized
        signing_key = await self._jwks.get_key(kid)
        if not _key_matches(signing_key, alg):
            raise Unauthorized
        claims = jwt.decode(
            token,
            key=signing_key.key,
            algorithms=[alg],
            audience=self.config.audience,
            issuer=self.config.issuer,
            leeway=self.config.leeway_s,
            options={"require": ["exp", "iss", "aud", "sub"]},
        )
        return _principal_from_claims(claims)


def _principal_from_claims(claims: dict[str, Any]) -> Principal:
    subject = claims.get("sub")
    tenant_raw = claims.get("tenant_id")
    if not isinstance(subject, str) or not subject or not isinstance(tenant_raw, str):
        raise Unauthorized
    try:
        tenant_id = UUID(tenant_raw)
    except ValueError:
        raise Unauthorized from None
    realm_access = claims.get("realm_access")
    raw_roles = realm_access.get("roles") if isinstance(realm_access, dict) else None
    roles = (
        frozenset(r for r in raw_roles if isinstance(r, str))
        if isinstance(raw_roles, list)
        else frozenset()
    )
    email = claims.get("email")
    username = claims.get("preferred_username")
    return Principal(
        subject=subject,
        tenant_id=tenant_id,
        roles=roles,
        email=email if isinstance(email, str) else None,
        is_service=isinstance(username, str) and username.startswith(_SERVICE_PREFIX),
    )


PrincipalDependency = Callable[..., Awaitable[Principal]]


def authenticate_dependency(auth: Authenticator) -> PrincipalDependency:
    """Build a FastAPI dependency returning the authenticated ``Principal``.

    Reads ``Authorization: Bearer <token>`` (scheme case-insensitive). With ``auth_off`` it
    returns a fixed local principal and never looks at the header (development only).
    """

    async def authenticate(authorization: Annotated[str | None, Header()] = None) -> Principal:
        if auth.config.auth_off:
            return LOCAL_PRINCIPAL
        if not authorization:
            raise Unauthorized
        parts = authorization.split(" ")
        if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1]:
            raise Unauthorized
        return await auth.verify(parts[1])

    return authenticate


def require_roles(*roles: str, authenticate: PrincipalDependency) -> PrincipalDependency:
    """Build a dependency that passes only principals holding at least one of ``roles``.

    ``authenticate`` is the dependency from ``authenticate_dependency``. Raises ``Forbidden``
    (403) otherwise.
    """
    if not roles:
        raise ValueError("require_roles needs at least one role")
    required = frozenset(roles)

    async def authorize(principal: Annotated[Principal, Depends(authenticate)]) -> Principal:
        if principal.roles.isdisjoint(required):
            raise Forbidden
        return principal

    return authorize
