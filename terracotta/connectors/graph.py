from datetime import UTC, datetime
from typing import Any, Literal
from urllib.parse import urlparse
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import ValidationError

from terracotta.connectors.base import (
    ConnectorError,
    MailboxAccount,
    MailboxSyncResult,
    Provider,
    SkippedMessage,
)
from terracotta.connectors.http import ReadOnlyHttpClient
from terracotta.dataset import GraphMessage, Mailbox, MailFolder

GRAPH_BASE_URL = "https://graph.microsoft.com/v1.0"
GRAPH_READONLY_SCOPES: tuple[str, ...] = ("Mail.Read", "offline_access")
_GRAPH_TIMEZONE_HEADERS: dict[str, str] = {"Prefer": 'outlook.timezone="UTC"'}
_DEFAULT_ODATA_TYPE = "#microsoft.graph.message"


def _to_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _format_graph_utc(value: datetime) -> str:
    return _to_utc(value).strftime("%Y-%m-%dT%H:%M:%SZ")


def _normalize_recipient(raw: Any) -> dict[str, dict[str, str]] | None:
    if not isinstance(raw, dict):
        return None
    email_address = raw.get("emailAddress")
    if not isinstance(email_address, dict):
        return None
    address = email_address.get("address")
    if not isinstance(address, str) or not address.strip():
        return None
    name = email_address.get("name")
    return {
        "emailAddress": {
            "name": name if isinstance(name, str) else "",
            "address": address.strip(),
        }
    }


def _normalize_recipients(raw: Any) -> list[dict[str, dict[str, str]]] | None:
    if raw is None:
        return []
    if not isinstance(raw, list):
        return None
    normalized: list[dict[str, dict[str, str]]] = []
    for item in raw:
        recipient = _normalize_recipient(item)
        if recipient is None:
            return None
        normalized.append(recipient)
    return normalized


_UTC_TIMEZONES = frozenset({"utc", "etc/utc", "coordinated universal time"})


def _normalize_graph_time(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    raw_dt = raw.get("dateTime")
    raw_tz = raw.get("timeZone")
    if not isinstance(raw_dt, str) or not raw_dt.strip():
        return None
    try:
        parsed = datetime.fromisoformat(raw_dt.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is not None:
        utc_dt = parsed.astimezone(UTC)
    elif isinstance(raw_tz, str) and raw_tz.strip():
        tz_name = raw_tz.strip()
        if tz_name.casefold() in _UTC_TIMEZONES:
            utc_dt = parsed.replace(tzinfo=UTC)
        else:
            try:
                utc_dt = parsed.replace(tzinfo=ZoneInfo(tz_name)).astimezone(UTC)
            except (ZoneInfoNotFoundError, ValueError):
                return None
    else:
        return None
    return {"dateTime": utc_dt, "timeZone": "UTC"}


def _normalize_body(raw: Any) -> dict[str, str] | None:
    if not isinstance(raw, dict):
        return None
    content = raw.get("content")
    if not isinstance(content, str):
        return None
    content_type = raw.get("contentType")
    return {
        "contentType": content_type
        if isinstance(content_type, str) and content_type.strip()
        else "text",
        "content": content,
    }


def _parse_graph_message(raw: Any) -> tuple[GraphMessage | None, SkippedMessage | None]:
    if not isinstance(raw, dict):
        return None, SkippedMessage(None, "Message entry is not a JSON object")

    msg_id = raw.get("id")
    msg_id_str = msg_id.strip() if isinstance(msg_id, str) and msg_id.strip() else None
    if msg_id_str is None:
        return None, SkippedMessage(None, "Missing message id")

    if raw.get("isDraft") is True:
        return None, None

    conversation_id = raw.get("conversationId")
    if not isinstance(conversation_id, str) or not conversation_id.strip():
        return None, SkippedMessage(msg_id_str, "Missing or blank conversationId")

    from_recipient = _normalize_recipient(raw.get("from"))
    if from_recipient is None:
        return None, SkippedMessage(msg_id_str, "Missing or invalid from recipient")

    sender = _normalize_recipient(raw.get("sender")) or from_recipient
    to_recipients = _normalize_recipients(raw.get("toRecipients"))
    cc_recipients = _normalize_recipients(raw.get("ccRecipients"))
    if to_recipients is None or cc_recipients is None:
        return None, SkippedMessage(msg_id_str, "Invalid recipient list")

    body = _normalize_body(raw.get("body"))
    if body is None:
        return None, SkippedMessage(msg_id_str, "Missing or invalid message body")

    sent = raw.get("sentDateTime") or raw.get("receivedDateTime")
    received = raw.get("receivedDateTime") or raw.get("sentDateTime")
    if not sent or not received:
        return None, SkippedMessage(msg_id_str, "Missing message timestamp")

    odata_type = raw.get("@odata.type")
    subject = raw.get("subject")
    parent_folder = raw.get("parentFolderId")

    candidate: dict[str, Any] = {
        "id": msg_id_str,
        "@odata.type": odata_type
        if isinstance(odata_type, str) and odata_type.strip()
        else _DEFAULT_ODATA_TYPE,
        "conversationId": conversation_id.strip(),
        "parentFolderId": parent_folder if isinstance(parent_folder, str) else "",
        "subject": subject if isinstance(subject, str) else "",
        "body": body,
        "sentDateTime": sent,
        "receivedDateTime": received,
        "sender": sender,
        "from": from_recipient,
        "toRecipients": to_recipients,
        "ccRecipients": cc_recipients,
        "meetingMessageType": raw.get("meetingMessageType"),
        "startDateTime": _normalize_graph_time(raw.get("startDateTime")),
        "endDateTime": _normalize_graph_time(raw.get("endDateTime")),
    }

    try:
        return GraphMessage.model_validate(candidate), None
    except ValidationError as error:
        first = error.errors()[0]["msg"] if error.errors() else "Validation failed"
        return None, SkippedMessage(msg_id_str, f"Invalid Graph message: {first}")


def _validate_next_link(base_url: str, next_link: str) -> str:
    cleaned = next_link.strip()
    base = urlparse(base_url)
    target = urlparse(cleaned)
    if (
        not target.scheme
        or not target.netloc
        or target.scheme.lower() != base.scheme.lower()
        or target.netloc.lower() != base.netloc.lower()
    ):
        raise ConnectorError(
            "Graph @odata.nextLink does not match configured base URL origin"
        )
    return cleaned


class GraphMailboxConnector:
    """Read-only Microsoft Graph (Outlook) mailbox connector."""

    provider: Provider = "graph"

    def __init__(
        self,
        account: MailboxAccount,
        http: ReadOnlyHttpClient,
        *,
        base_url: str = GRAPH_BASE_URL,
        mailbox_path: str = "me",
        page_size: int = 50,
        max_pages: int = 100,
    ) -> None:
        self._account = account
        self._http = http
        self._base_url = base_url.rstrip("/")
        self._mailbox_path = mailbox_path.strip("/")
        self._page_size = page_size
        self._max_pages = max_pages

    def fetch_mailbox(self, *, since: datetime | None = None) -> MailboxSyncResult:
        folders = [
            self._fetch_folder("inbox", "Inbox"),
            self._fetch_folder("sentitems", "Sent Items"),
        ]
        messages, skipped = self._fetch_messages(since=since)
        mailbox = Mailbox(
            user_id=self._account.user_id,
            userPrincipalName=self._account.email,
            displayName=self._account.display_name,
            mailFolders=folders,
            value=messages,
        )
        return MailboxSyncResult(
            provider=self.provider,
            mailbox=mailbox,
            skipped=tuple(skipped),
        )

    def _fetch_folder(
        self, well_known: Literal["inbox", "sentitems"], default_name: str
    ) -> MailFolder:
        url = f"{self._base_url}/{self._mailbox_path}/mailFolders/{well_known}"
        payload = self._http.get_json(url, params={"$select": "id,displayName"})
        folder_id = payload.get("id")
        if not isinstance(folder_id, str) or not folder_id.strip():
            raise ConnectorError(f"Graph mailFolder '{well_known}' missing id")
        display_name = payload.get("displayName")
        return MailFolder(
            id=folder_id.strip(),
            displayName=display_name
            if isinstance(display_name, str) and display_name.strip()
            else default_name,
            wellKnownName=well_known,
        )

    def _fetch_messages(
        self, *, since: datetime | None
    ) -> tuple[list[GraphMessage], list[SkippedMessage]]:
        messages: list[GraphMessage] = []
        skipped: list[SkippedMessage] = []
        seen_ids: set[str] = set()

        for well_known in ("inbox", "sentitems"):
            folder_messages, folder_skipped = self._fetch_folder_messages(
                well_known, since=since, seen_ids=seen_ids
            )
            messages.extend(folder_messages)
            skipped.extend(folder_skipped)

        return messages, skipped

    def _fetch_folder_messages(
        self,
        well_known: Literal["inbox", "sentitems"],
        *,
        since: datetime | None,
        seen_ids: set[str],
    ) -> tuple[list[GraphMessage], list[SkippedMessage]]:
        url: str | None = (
            f"{self._base_url}/{self._mailbox_path}/mailFolders/{well_known}/messages"
        )
        since_utc = _to_utc(since) if since is not None else None
        initial_params: dict[str, str] = {
            "$top": str(self._page_size),
            "$orderby": "receivedDateTime desc",
        }
        if since_utc is not None:
            initial_params["$filter"] = (
                f"receivedDateTime ge {_format_graph_utc(since_utc)}"
            )
        params: dict[str, str] | None = initial_params

        messages: list[GraphMessage] = []
        skipped: list[SkippedMessage] = []
        seen_links: set[str] = set()
        pages = 0

        while url is not None:
            pages += 1
            if pages > self._max_pages:
                raise ConnectorError(
                    f"Graph pagination exceeded {self._max_pages} pages"
                )
            payload = self._http.get_json(
                url, params=params, headers=_GRAPH_TIMEZONE_HEADERS
            )
            params = None

            raw_items = payload.get("value")
            if not isinstance(raw_items, list):
                raise ConnectorError("Graph messages response missing 'value' list")

            for raw in raw_items:
                parsed, skipped_item = _parse_graph_message(raw)
                if parsed is not None:
                    if (
                        since_utc is not None
                        and _to_utc(parsed.sentDateTime) < since_utc
                    ):
                        continue
                    if parsed.id not in seen_ids:
                        seen_ids.add(parsed.id)
                        messages.append(parsed)
                elif skipped_item is not None:
                    skipped.append(skipped_item)

            next_link = payload.get("@odata.nextLink")
            if next_link is None:
                url = None
            elif not isinstance(next_link, str) or not next_link.strip():
                raise ConnectorError("Graph response contained invalid @odata.nextLink")
            else:
                validated = _validate_next_link(self._base_url, next_link)
                if validated in seen_links:
                    raise ConnectorError("Graph pagination loop detected")
                seen_links.add(validated)
                url = validated

        return messages, skipped
