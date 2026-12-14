import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from typing import Any, Protocol

import httpx

from terracotta.connectors.base import (
    ConnectorError,
    ThrottledError,
    TokenExpiredError,
)

_RETRYABLE_STATUSES = frozenset({429, 502, 503, 504})


def _utc_now() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True)
class AccessToken:
    value: str
    expires_at: datetime | None = None

    def is_expired(
        self, *, now: datetime, leeway: timedelta = timedelta(seconds=60)
    ) -> bool:
        if self.expires_at is None:
            return False
        return now + leeway >= self.expires_at


class TokenProvider(Protocol):
    def get_token(self, *, force_refresh: bool = False) -> str: ...


class StaticTokenProvider:
    """Single pre-issued bearer token with no refresh capability."""

    def __init__(
        self,
        token: str,
        *,
        expires_at: datetime | None = None,
        clock: Callable[[], datetime] = _utc_now,
    ) -> None:
        cleaned = token.strip()
        if not cleaned:
            raise TokenExpiredError("Access token must not be empty")
        self._token = AccessToken(value=cleaned, expires_at=expires_at)
        self._clock = clock

    def get_token(self, *, force_refresh: bool = False) -> str:
        if force_refresh or self._token.is_expired(now=self._clock()):
            raise TokenExpiredError(
                "Access token expired and no refresh token is configured"
            )
        return self._token.value


class OAuthTokenProvider:
    """Refreshes OAuth 2.0 access tokens using a refresh token grant."""

    def __init__(
        self,
        *,
        token_url: str,
        client_id: str,
        refresh_token: str,
        client_secret: str | None = None,
        scopes: tuple[str, ...] = (),
        initial_token: AccessToken | None = None,
        client: httpx.Client | None = None,
        clock: Callable[[], datetime] = _utc_now,
        leeway: timedelta = timedelta(seconds=60),
    ) -> None:
        self._token_url = token_url
        self._client_id = client_id
        self._refresh_token = refresh_token
        self._client_secret = client_secret
        self._scopes = scopes
        self._token = initial_token
        self._client = client
        self._clock = clock
        self._leeway = leeway

    def get_token(self, *, force_refresh: bool = False) -> str:
        now = self._clock()
        if (
            not force_refresh
            and self._token is not None
            and not self._token.is_expired(now=now, leeway=self._leeway)
        ):
            return self._token.value
        self._token = self._refresh(now)
        return self._token.value

    def _refresh(self, now: datetime) -> AccessToken:
        payload: dict[str, str] = {
            "grant_type": "refresh_token",
            "client_id": self._client_id,
            "refresh_token": self._refresh_token,
        }
        if self._client_secret:
            payload["client_secret"] = self._client_secret
        if self._scopes:
            payload["scope"] = " ".join(self._scopes)

        try:
            if self._client is not None:
                response = self._client.post(self._token_url, data=payload)
            else:
                with httpx.Client(timeout=15.0) as client:
                    response = client.post(self._token_url, data=payload)
        except httpx.HTTPError:
            raise TokenExpiredError("Token refresh request failed") from None

        if response.status_code != 200:
            error_code = _extract_oauth_error(response)
            detail = f" ({error_code})" if error_code else ""
            raise TokenExpiredError(
                f"Token refresh failed with HTTP {response.status_code}{detail}"
            )

        try:
            data = response.json()
        except ValueError:
            raise TokenExpiredError("Token refresh returned invalid JSON") from None

        if not isinstance(data, dict):
            raise TokenExpiredError("Token refresh returned unexpected payload")

        access_token = data.get("access_token")
        if not isinstance(access_token, str) or not access_token.strip():
            raise TokenExpiredError("Token refresh response missing access_token")

        rotated_refresh = data.get("refresh_token")
        if isinstance(rotated_refresh, str) and rotated_refresh.strip():
            self._refresh_token = rotated_refresh.strip()

        expires_at: datetime | None = None
        expires_in = data.get("expires_in")
        if isinstance(expires_in, (int, float)) and expires_in > 0:
            expires_at = now + timedelta(seconds=float(expires_in))

        return AccessToken(value=access_token.strip(), expires_at=expires_at)


def _extract_oauth_error(response: httpx.Response) -> str | None:
    try:
        body = response.json()
    except ValueError:
        return None
    if isinstance(body, dict):
        error = body.get("error")
        if isinstance(error, str):
            return error
    return None


@dataclass(frozen=True)
class RetryPolicy:
    max_retries: int = 3
    base_delay_seconds: float = 1.0
    max_delay_seconds: float = 30.0


def parse_retry_after(header_value: str | None, *, now: datetime) -> float | None:
    if not header_value:
        return None
    stripped = header_value.strip()
    if not stripped:
        return None
    try:
        seconds = float(stripped)
    except ValueError:
        pass
    else:
        return max(0.0, seconds)

    try:
        retry_at = parsedate_to_datetime(stripped)
    except (TypeError, ValueError):
        return None
    if retry_at.tzinfo is None:
        retry_at = retry_at.replace(tzinfo=UTC)
    return max(0.0, (retry_at.astimezone(UTC) - now).total_seconds())


class ReadOnlyHttpClient:
    """Read-only HTTP client with OAuth refresh and rate-limit retries."""

    def __init__(
        self,
        token_provider: TokenProvider,
        *,
        client: httpx.Client | None = None,
        retry_policy: RetryPolicy = RetryPolicy(),
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], datetime] = _utc_now,
    ) -> None:
        self._token_provider = token_provider
        self._client = client
        self._retry_policy = retry_policy
        self._sleep = sleep
        self._clock = clock

    def get_json(
        self,
        url: str,
        *,
        params: Mapping[str, str] | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> dict[str, Any]:
        refreshed = False
        force_refresh = False
        attempt = 0

        while True:
            token = self._token_provider.get_token(force_refresh=force_refresh)
            force_refresh = False
            request_headers = dict(headers) if headers else {}
            request_headers["Authorization"] = f"Bearer {token}"
            request_headers["Accept"] = "application/json"
            try:
                response = self._send_get(url, params=params, headers=request_headers)
            except httpx.HTTPError as error:
                if attempt < self._retry_policy.max_retries:
                    self._sleep(self._backoff(attempt))
                    attempt += 1
                    continue
                raise ConnectorError(f"Mailbox API transport error: {error}") from None

            if response.status_code == 401:
                if not refreshed:
                    refreshed = True
                    force_refresh = True
                    continue
                raise TokenExpiredError("Mailbox API rejected refreshed access token")

            if response.status_code in _RETRYABLE_STATUSES:
                if attempt < self._retry_policy.max_retries:
                    delay = self._retry_delay(response, attempt)
                    if delay is not None:
                        self._sleep(delay)
                        attempt += 1
                        continue
                if response.status_code == 429:
                    raise ThrottledError(
                        "Mailbox API rate limit persisted after retries"
                    )
                raise ConnectorError(
                    f"Mailbox API returned HTTP {response.status_code} after retries"
                )

            if not 200 <= response.status_code < 300:
                raise ConnectorError(
                    f"Mailbox API request failed with HTTP {response.status_code}"
                )

            try:
                data = response.json()
            except ValueError:
                raise ConnectorError("Mailbox API returned invalid JSON") from None

            if not isinstance(data, dict):
                raise ConnectorError("Mailbox API returned non-object JSON payload")
            return data

    def _send_get(
        self,
        url: str,
        *,
        params: Mapping[str, str] | None,
        headers: Mapping[str, str],
    ) -> httpx.Response:
        if self._client is not None:
            return self._client.get(url, params=params, headers=headers)
        with httpx.Client(timeout=15.0) as client:
            return client.get(url, params=params, headers=headers)

    def _retry_delay(self, response: httpx.Response, attempt: int) -> float | None:
        retry_after = parse_retry_after(
            response.headers.get("Retry-After"), now=self._clock()
        )
        if retry_after is not None:
            if retry_after > self._retry_policy.max_delay_seconds:
                return None
            return retry_after
        return self._backoff(attempt)

    def _backoff(self, attempt: int) -> float:
        raw = self._retry_policy.base_delay_seconds * (2**attempt)
        return float(min(raw, self._retry_policy.max_delay_seconds))
