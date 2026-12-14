from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal, Protocol

from terracotta.dataset import Mailbox

Provider = Literal["synthetic", "graph", "gmail"]


class ConnectorError(Exception):
    """Base error raised by read-only mailbox connectors."""


class ConfigurationError(ConnectorError):
    """Raised when connector configuration is missing or invalid."""


class TokenExpiredError(ConnectorError):
    """Raised when an access token is expired and cannot be refreshed."""


class ThrottledError(ConnectorError):
    """Raised when provider rate limits persist after all retries."""


@dataclass(frozen=True)
class MailboxAccount:
    user_id: str
    email: str
    display_name: str


@dataclass(frozen=True)
class SkippedMessage:
    message_id: str | None
    reason: str


@dataclass(frozen=True)
class MailboxSyncResult:
    provider: Provider
    mailbox: Mailbox
    skipped: tuple[SkippedMessage, ...] = ()


class MailboxConnector(Protocol):
    provider: Provider

    def fetch_mailbox(self, *, since: datetime | None = None) -> MailboxSyncResult: ...


def _to_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


class SyntheticMailboxConnector:
    """Adapter exposing a bundled synthetic Mailbox through MailboxConnector."""

    provider: Provider = "synthetic"

    def __init__(self, mailbox: Mailbox) -> None:
        self._mailbox = mailbox

    def fetch_mailbox(self, *, since: datetime | None = None) -> MailboxSyncResult:
        if since is None:
            return MailboxSyncResult(provider=self.provider, mailbox=self._mailbox)
        cutoff = _to_utc(since)
        filtered = [
            message
            for message in self._mailbox.value
            if _to_utc(message.sentDateTime) >= cutoff
        ]
        mailbox = self._mailbox.model_copy(update={"value": filtered})
        return MailboxSyncResult(provider=self.provider, mailbox=mailbox)
