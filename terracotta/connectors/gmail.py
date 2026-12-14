import base64
import binascii
import re
from datetime import UTC, datetime
from email.errors import HeaderParseError
from email.header import decode_header, make_header
from email.message import EmailMessage
from email.utils import getaddresses, parsedate_to_datetime
from typing import Any
from urllib.parse import quote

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

GMAIL_BASE_URL = "https://gmail.googleapis.com/gmail/v1"
GMAIL_READONLY_SCOPES: tuple[str, ...] = (
    "https://www.googleapis.com/auth/gmail.readonly",
)
_GMAIL_ODATA_TYPE = "#microsoft.graph.message"
_SKIP_LABELS = frozenset({"DRAFT", "TRASH", "SPAM"})
_VIRTUAL_FOLDERS: tuple[MailFolder, ...] = (
    MailFolder(id="INBOX", displayName="Inbox", wellKnownName="inbox"),
    MailFolder(id="SENT", displayName="Sent", wellKnownName="sentitems"),
)


class _MalformedBodyError(Exception):
    pass


def _to_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _decode_header_text(value: str) -> str:
    try:
        return str(make_header(decode_header(value))).strip()
    except (HeaderParseError, ValueError, LookupError, UnicodeDecodeError):
        return value.strip()


def _parse_addresses(header_value: str | None) -> list[dict[str, dict[str, str]]]:
    if not header_value:
        return []
    recipients: list[dict[str, dict[str, str]]] = []
    for raw_name, raw_addr in getaddresses([header_value]):
        addr = raw_addr.strip()
        if "@" not in addr:
            continue
        recipients.append(
            {
                "emailAddress": {
                    "name": _decode_header_text(raw_name) if raw_name else "",
                    "address": addr,
                }
            }
        )
    return recipients


def _extract_headers(payload: dict[str, Any]) -> dict[str, str]:
    raw_headers = payload.get("headers")
    if not isinstance(raw_headers, list):
        return {}
    headers: dict[str, str] = {}
    for entry in raw_headers:
        if not isinstance(entry, dict):
            continue
        name = entry.get("name")
        value = entry.get("value")
        if isinstance(name, str) and isinstance(value, str):
            headers.setdefault(name.lower(), value)
    return headers


def _parse_timestamps(
    raw: dict[str, Any], date_header: str | None
) -> tuple[datetime, datetime] | None:
    received: datetime | None = None
    internal_date = raw.get("internalDate")
    if not isinstance(internal_date, bool) and isinstance(internal_date, (str, int)):
        try:
            millis = int(internal_date)
            received = datetime.fromtimestamp(millis / 1000.0, tz=UTC)
        except (ValueError, OverflowError, OSError):
            received = None

    sent: datetime | None = None
    if date_header:
        try:
            sent = _to_utc(parsedate_to_datetime(date_header))
        except (TypeError, ValueError, OverflowError, OSError):
            sent = None

    sent_at = sent or received
    received_at = received or sent
    if sent_at is None or received_at is None:
        return None
    return sent_at, received_at


_FOLDED_HEADER_RE = re.compile(r"\r?\n[ \t]+")


def _part_charset(part: dict[str, Any]) -> str:
    content_type = _extract_headers(part).get("content-type")
    if not content_type:
        return "utf-8"
    unfolded = _FOLDED_HEADER_RE.sub(" ", content_type)
    try:
        probe = EmailMessage()
        probe["Content-Type"] = unfolded
        charset = probe.get_content_charset()
    except (HeaderParseError, TypeError, ValueError):
        return "utf-8"
    return charset or "utf-8"


def _decode_base64url(data: str, *, charset: str = "utf-8") -> str:
    cleaned = data.strip()
    if not cleaned:
        return ""
    padded = cleaned + "=" * (-len(cleaned) % 4)
    try:
        raw_bytes = base64.b64decode(
            padded.encode("ascii"), altchars=b"-_", validate=True
        )
    except (binascii.Error, UnicodeEncodeError, ValueError):
        raise _MalformedBodyError("Invalid base64url message body") from None
    try:
        return raw_bytes.decode(charset, errors="replace")
    except (LookupError, UnicodeError, ValueError, TypeError):
        return raw_bytes.decode("utf-8", errors="replace")


def _is_attachment(part: dict[str, Any]) -> bool:
    filename = part.get("filename")
    if isinstance(filename, str) and filename.strip():
        return True
    headers = _extract_headers(part)
    disposition = headers.get("content-disposition", "").strip().lower()
    return disposition.startswith("attachment")


def _walk_mime_parts(
    part: dict[str, Any], *, plain: list[str], html: list[str]
) -> None:
    if _is_attachment(part):
        return
    mime_type = str(part.get("mimeType") or "").lower()
    body = part.get("body")
    if isinstance(body, dict) and isinstance(body.get("data"), str):
        charset = _part_charset(part)
        if mime_type == "text/plain":
            decoded = _decode_base64url(body["data"], charset=charset)
            if decoded.strip():
                plain.append(decoded)
        elif mime_type == "text/html":
            decoded = _decode_base64url(body["data"], charset=charset)
            if decoded.strip():
                html.append(decoded)

    parts = part.get("parts")
    if isinstance(parts, list):
        for child in parts:
            if isinstance(child, dict):
                _walk_mime_parts(child, plain=plain, html=html)


def _extract_body(payload: dict[str, Any], snippet: Any) -> dict[str, str]:
    plain: list[str] = []
    html: list[str] = []
    _walk_mime_parts(payload, plain=plain, html=html)
    if plain:
        return {"contentType": "text", "content": "\n".join(plain)}
    if html:
        return {"contentType": "html", "content": "\n".join(html)}
    fallback = snippet if isinstance(snippet, str) else ""
    return {"contentType": "text", "content": fallback}


def _parse_gmail_message(raw: Any) -> tuple[GraphMessage | None, SkippedMessage | None]:
    if not isinstance(raw, dict):
        return None, SkippedMessage(None, "Gmail message response is not a JSON object")

    msg_id = raw.get("id")
    msg_id_str = msg_id.strip() if isinstance(msg_id, str) and msg_id.strip() else None
    if msg_id_str is None:
        return None, SkippedMessage(None, "Missing Gmail message id")

    raw_labels = raw.get("labelIds")
    labels = (
        {str(label) for label in raw_labels if isinstance(label, str)}
        if isinstance(raw_labels, list)
        else set()
    )
    if labels & _SKIP_LABELS:
        return None, None

    thread_id = raw.get("threadId")
    if not isinstance(thread_id, str) or not thread_id.strip():
        return None, SkippedMessage(msg_id_str, "Missing or blank Gmail threadId")

    payload = raw.get("payload")
    if not isinstance(payload, dict):
        return None, SkippedMessage(msg_id_str, "Missing Gmail message payload")

    headers = _extract_headers(payload)
    from_list = _parse_addresses(headers.get("from"))
    if not from_list:
        return None, SkippedMessage(msg_id_str, "Missing or invalid From header")

    timestamps = _parse_timestamps(raw, headers.get("date"))
    if timestamps is None:
        return None, SkippedMessage(msg_id_str, "Missing or invalid message timestamp")
    sent_at, received_at = timestamps

    try:
        body = _extract_body(payload, raw.get("snippet"))
    except _MalformedBodyError as error:
        return None, SkippedMessage(msg_id_str, str(error))

    subject = _decode_header_text(headers.get("subject", ""))
    parent_folder = "SENT" if "SENT" in labels else "INBOX"

    candidate: dict[str, Any] = {
        "id": msg_id_str,
        "@odata.type": _GMAIL_ODATA_TYPE,
        "conversationId": thread_id.strip(),
        "parentFolderId": parent_folder,
        "subject": subject,
        "body": body,
        "sentDateTime": sent_at,
        "receivedDateTime": received_at,
        "sender": from_list[0],
        "from": from_list[0],
        "toRecipients": _parse_addresses(headers.get("to")),
        "ccRecipients": _parse_addresses(headers.get("cc")),
    }

    try:
        return GraphMessage.model_validate(candidate), None
    except ValidationError as error:
        first = error.errors()[0]["msg"] if error.errors() else "Validation failed"
        return None, SkippedMessage(msg_id_str, f"Invalid Gmail message: {first}")


class GmailMailboxConnector:
    """Read-only Gmail API connector mapping Gmail threadId to conversationId."""

    provider: Provider = "gmail"

    def __init__(
        self,
        account: MailboxAccount,
        http: ReadOnlyHttpClient,
        *,
        base_url: str = GMAIL_BASE_URL,
        user_id: str = "me",
        page_size: int = 100,
        max_pages: int = 100,
    ) -> None:
        self._account = account
        self._http = http
        self._base_url = base_url.rstrip("/")
        self._user_id = user_id.strip("/")
        self._page_size = page_size
        self._max_pages = max_pages

    def fetch_mailbox(self, *, since: datetime | None = None) -> MailboxSyncResult:
        since_utc = _to_utc(since) if since is not None else None
        message_ids, skipped = self._list_message_ids(since_utc=since_utc)
        messages: list[GraphMessage] = []

        for msg_id in message_ids:
            quoted_id = quote(msg_id, safe="")
            url = f"{self._base_url}/users/{self._user_id}/messages/{quoted_id}"
            raw = self._http.get_json(url, params={"format": "full"})
            parsed, skipped_item = _parse_gmail_message(raw)
            if skipped_item is not None:
                skipped.append(skipped_item)
            elif parsed is not None:
                if since_utc is None or _to_utc(parsed.sentDateTime) >= since_utc:
                    messages.append(parsed)

        mailbox = Mailbox(
            user_id=self._account.user_id,
            userPrincipalName=self._account.email,
            displayName=self._account.display_name,
            mailFolders=list(_VIRTUAL_FOLDERS),
            value=messages,
        )
        return MailboxSyncResult(
            provider=self.provider,
            mailbox=mailbox,
            skipped=tuple(skipped),
        )

    def _list_message_ids(
        self, *, since_utc: datetime | None
    ) -> tuple[list[str], list[SkippedMessage]]:
        url = f"{self._base_url}/users/{self._user_id}/messages"
        seen_ids: set[str] = set()
        ordered_ids: list[str] = []
        skipped: list[SkippedMessage] = []
        seen_tokens: set[str] = set()
        page_token: str | None = None
        pages = 0

        while True:
            pages += 1
            if pages > self._max_pages:
                raise ConnectorError(
                    f"Gmail pagination exceeded {self._max_pages} pages"
                )
            params: dict[str, str] = {"maxResults": str(self._page_size)}
            if since_utc is not None:
                params["q"] = f"after:{int(since_utc.timestamp())}"
            if page_token is not None:
                params["pageToken"] = page_token

            payload = self._http.get_json(url, params=params)
            raw_list = payload.get("messages", [])
            if not isinstance(raw_list, list):
                raise ConnectorError("Gmail list response 'messages' must be a list")

            for item in raw_list:
                if not isinstance(item, dict):
                    skipped.append(
                        SkippedMessage(None, "Gmail list entry is not a JSON object")
                    )
                    continue
                msg_id = item.get("id")
                if not isinstance(msg_id, str) or not msg_id.strip():
                    skipped.append(SkippedMessage(None, "Gmail list entry missing id"))
                    continue
                cleaned = msg_id.strip()
                if cleaned not in seen_ids:
                    seen_ids.add(cleaned)
                    ordered_ids.append(cleaned)

            next_token = payload.get("nextPageToken")
            if next_token is None:
                break
            if not isinstance(next_token, str) or not next_token.strip():
                raise ConnectorError("Gmail response contained invalid nextPageToken")
            if next_token in seen_tokens:
                raise ConnectorError("Gmail pagination loop detected")
            seen_tokens.add(next_token)
            page_token = next_token

        return ordered_ids, skipped
