"""Resilient httpx client: explicit timeouts, idempotent-only retries, request-id propagation."""

import asyncio
import math
import random
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from types import TracebackType
from typing import Any, Self

import httpx

from sentinel_platform.context import request_id_var

_DEFAULT_TIMEOUT = httpx.Timeout(connect=3, read=10, write=10, pool=3)
_DEFAULT_USER_AGENT = "Sentinel/0.0.0"
_MAX_ATTEMPTS = 5
_IDEMPOTENT_METHODS = frozenset({"GET", "HEAD", "OPTIONS", "PUT", "DELETE"})

Sleep = Callable[[float], Awaitable[None]]


@dataclass(frozen=True)
class RetryPolicy:
    """Retry budget and backoff; retries are applied only to idempotent requests."""

    attempts: int = 3
    base_delay_s: float = 0.2
    max_delay_s: float = 5
    retry_statuses: frozenset[int] = frozenset({408, 429, 502, 503, 504})

    def __post_init__(self) -> None:
        if not 1 <= self.attempts <= _MAX_ATTEMPTS:
            raise ValueError(f"attempts must be between 1 and {_MAX_ATTEMPTS}")
        if self.base_delay_s < 0 or self.max_delay_s < 0:
            raise ValueError("retry delays must be non-negative")


class ServiceClient:
    """Async HTTP client with explicit timeouts and safe retries.

    POST/PATCH are retried only when the caller supplies an idempotency key, which is sent
    unchanged on every attempt. Redirects are never followed.
    """

    def __init__(
        self,
        base_url: str,
        *,
        timeout: httpx.Timeout | float | None = None,
        user_agent: str = _DEFAULT_USER_AGENT,
        retry_policy: RetryPolicy | None = None,
        sleep: Sleep | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._policy = retry_policy if retry_policy is not None else RetryPolicy()
        self._sleep: Sleep = sleep if sleep is not None else asyncio.sleep
        self._client = httpx.AsyncClient(
            base_url=base_url,
            timeout=timeout if timeout is not None else _DEFAULT_TIMEOUT,
            follow_redirects=False,
            headers={"User-Agent": user_agent},
            transport=transport,
        )

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        await self._client.aclose()

    async def request(
        self,
        method: str,
        url: str,
        *,
        idempotency_key: str | None = None,
        **kwargs: Any,
    ) -> httpx.Response:
        method = method.upper()
        headers = httpx.Headers(kwargs.pop("headers", None))
        request_id = request_id_var.get()
        if request_id is not None:
            headers["X-Request-ID"] = request_id
        if idempotency_key is not None:
            headers["Idempotency-Key"] = idempotency_key

        retryable = method in _IDEMPOTENT_METHODS or idempotency_key is not None
        attempts = self._policy.attempts if retryable else 1
        last_response: httpx.Response | None = None

        for attempt in range(attempts):
            try:
                response = await self._client.request(method, url, headers=headers, **kwargs)
            except httpx.TransportError:
                if attempt + 1 >= attempts:
                    raise
                await self._sleep(self._backoff_delay(attempt))
                continue

            last_response = response
            if not retryable or response.status_code not in self._policy.retry_statuses:
                return response
            if attempt + 1 >= attempts:
                return response
            await self._sleep(self._retry_delay(attempt, response))

        # ``attempts`` is always >= 1, so the loop above returns or raises.
        assert last_response is not None
        return last_response

    async def get(self, url: str, **kwargs: Any) -> httpx.Response:
        return await self.request("GET", url, **kwargs)

    async def post(self, url: str, **kwargs: Any) -> httpx.Response:
        return await self.request("POST", url, **kwargs)

    async def put(self, url: str, **kwargs: Any) -> httpx.Response:
        return await self.request("PUT", url, **kwargs)

    async def patch(self, url: str, **kwargs: Any) -> httpx.Response:
        return await self.request("PATCH", url, **kwargs)

    async def delete(self, url: str, **kwargs: Any) -> httpx.Response:
        return await self.request("DELETE", url, **kwargs)

    def _retry_delay(self, attempt: int, response: httpx.Response) -> float:
        retry_after = _parse_retry_after(response.headers.get("Retry-After"))
        if retry_after is not None:
            return min(retry_after, self._policy.max_delay_s)
        return self._backoff_delay(attempt)

    def _backoff_delay(self, attempt: int) -> float:
        cap = min(self._policy.max_delay_s, self._policy.base_delay_s * (2**attempt))
        return random.uniform(0, cap)  # noqa: S311 - jitter, not a security decision


def _parse_retry_after(value: str | None) -> float | None:
    """Parse the seconds form of Retry-After; HTTP-date and malformed values are ignored."""
    if value is None:
        return None
    try:
        seconds = float(value)
    except ValueError:
        return None
    if not math.isfinite(seconds) or seconds < 0:
        return None
    return seconds
