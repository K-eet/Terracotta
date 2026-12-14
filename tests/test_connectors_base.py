from datetime import UTC, datetime, timedelta

import httpx
import pytest

from terracotta.connectors import (
    AccessToken,
    ConnectorError,
    OAuthTokenProvider,
    ReadOnlyHttpClient,
    RetryPolicy,
    StaticTokenProvider,
    SyntheticMailboxConnector,
    ThrottledError,
    TokenExpiredError,
)
from terracotta.dataset import Dataset


def test_synthetic_connector_returns_mailbox_and_filters_since(
    dataset: Dataset,
) -> None:
    box = dataset.mailbox.mailboxes[0]
    connector = SyntheticMailboxConnector(box)

    full = connector.fetch_mailbox()
    assert full.provider == "synthetic"
    assert full.skipped == ()
    assert len(full.mailbox.value) == len(box.value)

    cutoff = max(msg.sentDateTime for msg in box.value)
    recent = connector.fetch_mailbox(since=cutoff)
    assert recent.mailbox.value
    assert all(msg.sentDateTime >= cutoff for msg in recent.mailbox.value)


def test_static_token_provider_rejects_expired_and_forced_refresh() -> None:
    now = datetime(2026, 12, 14, 10, 0, tzinfo=UTC)
    provider = StaticTokenProvider(
        "tok-valid",
        expires_at=now + timedelta(minutes=5),
        clock=lambda: now,
    )
    assert provider.get_token() == "tok-valid"

    with pytest.raises(TokenExpiredError):
        provider.get_token(force_refresh=True)

    expired = StaticTokenProvider(
        "tok-old",
        expires_at=now + timedelta(seconds=30),
        clock=lambda: now,
    )
    with pytest.raises(TokenExpiredError):
        expired.get_token()


def test_oauth_token_provider_proactive_and_reactive_refresh() -> None:
    now = datetime(2026, 12, 14, 10, 0, tzinfo=UTC)
    calls: list[dict[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        form = dict(
            pair.split("=", 1) for pair in request.content.decode().split("&") if pair
        )
        calls.append(form)
        return httpx.Response(
            200,
            json={
                "access_token": f"fresh-{len(calls)}",
                "expires_in": 3600,
                "refresh_token": f"rotated-{len(calls)}",
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    provider = OAuthTokenProvider(
        token_url="https://auth.example.test/token",
        client_id="client-123",
        refresh_token="initial-refresh",
        scopes=("Mail.Read",),
        initial_token=AccessToken("stale", expires_at=now + timedelta(seconds=10)),
        client=client,
        clock=lambda: now,
    )

    assert provider.get_token() == "fresh-1"
    assert provider.get_token() == "fresh-1"
    assert len(calls) == 1
    assert calls[0]["refresh_token"] == "initial-refresh"

    assert provider.get_token(force_refresh=True) == "fresh-2"
    assert calls[1]["refresh_token"] == "rotated-1"


def test_oauth_token_provider_failure_does_not_leak_secrets() -> None:
    secret = "super-secret-refresh-token"

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(400, json={"error": "invalid_grant"})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    provider = OAuthTokenProvider(
        token_url="https://auth.example.test/token",
        client_id="client-123",
        refresh_token=secret,
        client_secret="super-secret-client",
        client=client,
    )

    with pytest.raises(TokenExpiredError, match="invalid_grant") as exc_info:
        provider.get_token()
    assert secret not in str(exc_info.value)
    assert "super-secret-client" not in str(exc_info.value)


def test_http_client_retries_429_with_retry_after_and_http_date() -> None:
    now = datetime(2026, 12, 14, 10, 0, 0, tzinfo=UTC)
    slept: list[float] = []
    responses = [
        httpx.Response(429, headers={"Retry-After": "3"}),
        httpx.Response(429, headers={"Retry-After": "Mon, 14 Dec 2026 10:00:05 GMT"}),
        httpx.Response(200, json={"ok": True}),
    ]

    def handler(_: httpx.Request) -> httpx.Response:
        return responses.pop(0)

    http = ReadOnlyHttpClient(
        StaticTokenProvider("tok-1"),
        client=httpx.Client(transport=httpx.MockTransport(handler)),
        retry_policy=RetryPolicy(
            max_retries=3, base_delay_seconds=1.0, max_delay_seconds=10.0
        ),
        sleep=slept.append,
        clock=lambda: now,
    )

    assert http.get_json("https://api.example.test/messages") == {"ok": True}
    assert slept == [3.0, 5.0]


def test_http_client_raises_throttled_when_429_retries_exhausted() -> None:
    slept: list[float] = []

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(429)

    http = ReadOnlyHttpClient(
        StaticTokenProvider("tok-1"),
        client=httpx.Client(transport=httpx.MockTransport(handler)),
        retry_policy=RetryPolicy(
            max_retries=2, base_delay_seconds=0.5, max_delay_seconds=5.0
        ),
        sleep=slept.append,
    )

    with pytest.raises(ThrottledError):
        http.get_json("https://api.example.test/messages")
    assert slept == [0.5, 1.0]


def test_http_client_does_not_cut_short_retry_after_above_max_delay() -> None:
    slept: list[float] = []
    calls = 0

    def handler(_: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(429, headers={"Retry-After": "120"})

    http = ReadOnlyHttpClient(
        StaticTokenProvider("tok-1"),
        client=httpx.Client(transport=httpx.MockTransport(handler)),
        retry_policy=RetryPolicy(
            max_retries=3, base_delay_seconds=1.0, max_delay_seconds=30.0
        ),
        sleep=slept.append,
    )

    with pytest.raises(ThrottledError):
        http.get_json("https://api.example.test/messages")
    assert calls == 1
    assert slept == []


def test_http_client_refreshes_once_on_401() -> None:
    seen_auth: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/token":
            return httpx.Response(
                200, json={"access_token": "tok-refreshed", "expires_in": 3600}
            )
        seen_auth.append(request.headers["Authorization"])
        if len(seen_auth) == 1:
            return httpx.Response(401)
        return httpx.Response(200, json={"value": []})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    tokens = OAuthTokenProvider(
        token_url="https://auth.example.test/token",
        client_id="cid",
        refresh_token="rtok",
        initial_token=AccessToken("tok-initial"),
        client=client,
    )
    http = ReadOnlyHttpClient(tokens, client=client)

    assert http.get_json("https://api.example.test/messages") == {"value": []}
    assert seen_auth == ["Bearer tok-initial", "Bearer tok-refreshed"]


def test_http_client_does_not_re_refresh_token_on_retry_after_401() -> None:
    token_calls = 0
    api_calls = 0
    slept: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal token_calls, api_calls
        if request.url.path == "/token":
            token_calls += 1
            return httpx.Response(
                200,
                json={"access_token": f"tok-{token_calls}", "expires_in": 3600},
            )
        api_calls += 1
        if api_calls == 1:
            return httpx.Response(401)
        if api_calls == 2:
            return httpx.Response(503)
        assert request.headers["Authorization"] == "Bearer tok-1"
        return httpx.Response(200, json={"ok": True})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    tokens = OAuthTokenProvider(
        token_url="https://auth.example.test/token",
        client_id="cid",
        refresh_token="rtok",
        initial_token=AccessToken("tok-initial"),
        client=client,
    )
    http = ReadOnlyHttpClient(
        tokens,
        client=client,
        retry_policy=RetryPolicy(max_retries=2, base_delay_seconds=0.5),
        sleep=slept.append,
    )

    assert http.get_json("https://api.example.test/messages") == {"ok": True}
    assert token_calls == 1
    assert slept == [0.5]


def test_http_client_raises_token_expired_when_401_persists() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/token":
            return httpx.Response(200, json={"access_token": "tok-refreshed"})
        return httpx.Response(401)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    tokens = OAuthTokenProvider(
        token_url="https://auth.example.test/token",
        client_id="cid",
        refresh_token="rtok",
        initial_token=AccessToken("tok-initial"),
        client=client,
    )
    http = ReadOnlyHttpClient(tokens, client=client)

    with pytest.raises(TokenExpiredError):
        http.get_json("https://api.example.test/messages")


def test_http_client_rejects_invalid_json_payload() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"not-json")

    http = ReadOnlyHttpClient(
        StaticTokenProvider("tok-1"),
        client=httpx.Client(transport=httpx.MockTransport(handler)),
    )

    with pytest.raises(ConnectorError, match="invalid JSON"):
        http.get_json("https://api.example.test/messages")
