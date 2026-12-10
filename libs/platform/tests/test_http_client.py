"""Behaviour tests for the resilient HTTP client (MockTransport + injected sleep)."""

from collections.abc import Sequence

import httpx
import pytest

from sentinel_platform.context import request_id_var
from sentinel_platform.http_client import RetryPolicy, ServiceClient

_Response = int | httpx.Response | Exception


class SleepRecorder:
    def __init__(self) -> None:
        self.calls: list[float] = []

    async def __call__(self, delay: float) -> None:
        self.calls.append(delay)


def _client(
    responses: Sequence[_Response],
    *,
    policy: RetryPolicy | None = None,
    sleep: SleepRecorder | None = None,
    user_agent: str = "Sentinel/test",
) -> tuple[ServiceClient, list[httpx.Request]]:
    queue = list(responses)
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        item = queue.pop(0)
        if isinstance(item, Exception):
            raise item
        if isinstance(item, httpx.Response):
            return item
        return httpx.Response(item)

    client = ServiceClient(
        "http://test",
        transport=httpx.MockTransport(handler),
        retry_policy=policy,
        sleep=sleep,
        user_agent=user_agent,
    )
    return client, requests


async def test_get_retries_retryable_status_then_returns_success() -> None:
    sleep = SleepRecorder()
    client, requests = _client([503, 503, 200], sleep=sleep)

    async with client:
        response = await client.get("/probe")

    assert response.status_code == 200
    assert len(requests) == 3
    assert len(sleep.calls) == 2
    assert 0 <= sleep.calls[0] <= 0.2
    assert 0 <= sleep.calls[1] <= 0.4


async def test_get_returns_last_response_after_attempts_exhausted() -> None:
    sleep = SleepRecorder()
    client, requests = _client([503, 503, 503], policy=RetryPolicy(attempts=3), sleep=sleep)

    async with client:
        response = await client.get("/probe")

    assert response.status_code == 503
    assert len(requests) == 3
    assert len(sleep.calls) == 2


async def test_post_without_key_is_attempted_once() -> None:
    sleep = SleepRecorder()
    client, requests = _client([503, 200], sleep=sleep)

    async with client:
        response = await client.post("/write", json={"value": 1})

    assert response.status_code == 503
    assert len(requests) == 1
    assert sleep.calls == []
    assert "Idempotency-Key" not in requests[0].headers


async def test_post_with_idempotency_key_is_retried_with_same_key() -> None:
    sleep = SleepRecorder()
    client, requests = _client([503, 503, 200], sleep=sleep)

    async with client:
        response = await client.post("/write", idempotency_key="order-1", json={"value": 1})

    assert response.status_code == 200
    assert len(requests) == 3
    assert {request.headers["Idempotency-Key"] for request in requests} == {"order-1"}
    assert len(sleep.calls) == 2


async def test_put_is_retried_without_idempotency_key() -> None:
    sleep = SleepRecorder()
    client, requests = _client([502, 204], sleep=sleep)

    async with client:
        response = await client.put("/resource")

    assert response.status_code == 204
    assert len(requests) == 2
    assert "Idempotency-Key" not in requests[0].headers


async def test_read_timeout_is_retried_then_raised() -> None:
    sleep = SleepRecorder()
    timeout = httpx.ReadTimeout("read timed out")
    client, requests = _client([timeout, timeout, timeout], policy=RetryPolicy(3), sleep=sleep)

    with pytest.raises(httpx.ReadTimeout):
        async with client:
            await client.get("/probe")

    assert len(requests) == 3
    assert len(sleep.calls) == 2


async def test_post_transport_error_is_not_retried() -> None:
    sleep = SleepRecorder()
    timeout = httpx.ConnectTimeout("connect timed out")
    client, requests = _client([timeout, timeout], sleep=sleep)

    with pytest.raises(httpx.ConnectTimeout):
        async with client:
            await client.post("/write")

    assert len(requests) == 1
    assert sleep.calls == []


@pytest.mark.parametrize(("retry_after", "expected"), [("2", 2.0), ("3600", 5.0)])
async def test_retry_after_seconds_is_honoured_and_capped(
    retry_after: str, expected: float
) -> None:
    sleep = SleepRecorder()
    client, _ = _client(
        [httpx.Response(429, headers={"Retry-After": retry_after}), 200],
        policy=RetryPolicy(max_delay_s=5),
        sleep=sleep,
    )

    async with client:
        response = await client.get("/probe")

    assert response.status_code == 200
    assert sleep.calls == [expected]


async def test_invalid_retry_after_falls_back_to_jitter() -> None:
    sleep = SleepRecorder()
    client, _ = _client(
        [httpx.Response(503, headers={"Retry-After": "Wed, 21 Oct 2015 07:28:00 GMT"}), 200],
        policy=RetryPolicy(base_delay_s=0.2, max_delay_s=5),
        sleep=sleep,
    )

    async with client:
        response = await client.get("/probe")

    assert response.status_code == 200
    assert len(sleep.calls) == 1
    assert 0 <= sleep.calls[0] <= 0.2


async def test_redirect_is_returned_without_being_followed() -> None:
    sleep = SleepRecorder()
    client, requests = _client(
        [httpx.Response(302, headers={"Location": "http://test/next"})], sleep=sleep
    )

    async with client:
        response = await client.get("/old")

    assert response.status_code == 302
    assert response.headers["Location"] == "http://test/next"
    assert len(requests) == 1


async def test_request_id_is_propagated_only_when_context_is_set() -> None:
    client, requests = _client([200, 200])

    async with client:
        token = request_id_var.set("req-123")
        try:
            await client.get("/with-id")
        finally:
            request_id_var.reset(token)
        await client.get("/without-id")

    assert requests[0].headers["X-Request-ID"] == "req-123"
    assert "X-Request-ID" not in requests[1].headers


async def test_caller_headers_are_preserved_and_not_mutated() -> None:
    client, requests = _client([200])
    headers = {"X-Custom": "value"}

    async with client:
        await client.get("/probe", headers=headers)

    assert requests[0].headers["X-Custom"] == "value"
    assert headers == {"X-Custom": "value"}


async def test_user_agent_is_configurable() -> None:
    client, requests = _client([200], user_agent="Sentinel/9.9.9")

    async with client:
        await client.get("/probe")

    assert requests[0].headers["User-Agent"] == "Sentinel/9.9.9"


async def test_context_manager_closes_the_underlying_client() -> None:
    client, _ = _client([200])

    async with client:
        await client.get("/probe")

    with pytest.raises(RuntimeError):
        await client.get("/probe")


def test_retry_policy_defaults_and_allowed_bounds() -> None:
    policy = RetryPolicy()

    assert policy.attempts == 3
    assert policy.base_delay_s == 0.2
    assert policy.max_delay_s == 5
    assert policy.retry_statuses == frozenset({408, 429, 502, 503, 504})
    assert RetryPolicy(attempts=1).attempts == 1
    assert RetryPolicy(attempts=5).attempts == 5


@pytest.mark.parametrize("attempts", [0, 6])
def test_retry_policy_rejects_out_of_range_attempts(attempts: int) -> None:
    with pytest.raises(ValueError):
        RetryPolicy(attempts=attempts)
