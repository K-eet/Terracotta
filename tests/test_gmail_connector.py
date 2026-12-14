import base64
from datetime import UTC, date, datetime
from typing import Any

import httpx
import pytest

from terracotta.agent import assess
from terracotta.connectors import (
    AccessToken,
    ConnectorError,
    GmailMailboxConnector,
    MailboxAccount,
    OAuthTokenProvider,
    ReadOnlyHttpClient,
    RetryPolicy,
    StaticTokenProvider,
    TokenExpiredError,
)
from terracotta.contracts import Rules
from terracotta.dataset import (
    CRMExport,
    Dataset,
    Lender,
    MailboxExport,
    SignalExport,
    Team,
    TeamMember,
)

ACCOUNT = MailboxAccount(
    user_id="usr_eleanor",
    email="eleanor@ashbrookgc.com",
    display_name="Eleanor Whitcombe",
)


def _b64(text: str) -> str:
    return base64.urlsafe_b64encode(text.encode("utf-8")).decode("ascii").rstrip("=")


def _gmail_message(
    msg_id: str,
    thread_id: str,
    *,
    labels: list[str] | None = None,
    from_header: str = "Eleanor Whitcombe <eleanor@ashbrookgc.com>",
    to_header: str = "Luca Mancini <luca@kindra.co>",
    cc_header: str | None = None,
    subject: str = "Ashbrook <> Kindra",
    plain_body: str | None = "Would love to introduce Ashbrook Growth Capital.",
    html_body: str | None = None,
    sent_at: datetime = datetime(2026, 12, 10, 9, 0, tzinfo=UTC),
) -> dict[str, Any]:
    headers = [
        {"name": "From", "value": from_header},
        {"name": "To", "value": to_header},
        {"name": "Subject", "value": subject},
    ]
    if cc_header:
        headers.append({"name": "Cc", "value": cc_header})

    parts: list[dict[str, Any]] = []
    if plain_body is not None:
        parts.append({"mimeType": "text/plain", "body": {"data": _b64(plain_body)}})
    if html_body is not None:
        parts.append({"mimeType": "text/html", "body": {"data": _b64(html_body)}})

    payload: dict[str, Any] = {
        "mimeType": "multipart/alternative",
        "headers": headers,
        "parts": parts,
    }
    return {
        "id": msg_id,
        "threadId": thread_id,
        "labelIds": labels if labels is not None else ["SENT"],
        "internalDate": str(int(sent_at.timestamp() * 1000)),
        "payload": payload,
    }


def test_gmail_connector_paginates_deduplicates_and_filters_since() -> None:
    list_queries: list[dict[str, str]] = []
    messages = {
        "g-1": _gmail_message("g-1", "thr-1"),
        "g-2": _gmail_message(
            "g-2",
            "thr-1",
            labels=["INBOX"],
            from_header="Luca Mancini <luca@kindra.co>",
            to_header="Eleanor Whitcombe <eleanor@ashbrookgc.com>",
            plain_body="Happy to chat next week?",
            sent_at=datetime(2026, 12, 11, 10, 0, tzinfo=UTC),
        ),
        "g-old": _gmail_message(
            "g-old",
            "thr-old",
            sent_at=datetime(2026, 11, 30, 23, 0, tzinfo=UTC),
        ),
    }

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/messages"):
            params = dict(request.url.params)
            list_queries.append(params)
            if params.get("pageToken") == "page-2":
                return httpx.Response(
                    200,
                    json={
                        "messages": [
                            {"id": "g-1"},
                            {"id": "g-2"},
                            {"id": "g-old"},
                        ]
                    },
                )
            return httpx.Response(
                200,
                json={"messages": [{"id": "g-1"}], "nextPageToken": "page-2"},
            )
        msg_id = request.url.path.rsplit("/", 1)[-1]
        return httpx.Response(200, json=messages[msg_id])

    http = ReadOnlyHttpClient(
        StaticTokenProvider("tok-1"),
        client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    since = datetime(2026, 12, 1, 0, 0, tzinfo=UTC)
    result = GmailMailboxConnector(ACCOUNT, http, page_size=1).fetch_mailbox(
        since=since
    )

    assert result.provider == "gmail"
    assert result.skipped == ()
    assert [m.id for m in result.mailbox.value] == ["g-1", "g-2"]
    assert list_queries[0]["q"] == f"after:{int(since.timestamp())}"
    assert list_queries[1]["pageToken"] == "page-2"


def test_gmail_connector_detects_pagination_loop() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"messages": [], "nextPageToken": "loop"})

    http = ReadOnlyHttpClient(
        StaticTokenProvider("tok-1"),
        client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    with pytest.raises(ConnectorError, match="pagination loop"):
        GmailMailboxConnector(ACCOUNT, http).fetch_mailbox()


def test_gmail_connector_retries_throttling_and_refreshes_expired_token() -> None:
    slept: list[float] = []
    get_calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal get_calls
        if request.url.path.endswith("/token"):
            return httpx.Response(
                200, json={"access_token": "tok-new", "expires_in": 3600}
            )
        if request.url.path.endswith("/messages"):
            return httpx.Response(200, json={"messages": [{"id": "g-1"}]})
        get_calls += 1
        if get_calls == 1:
            return httpx.Response(429, headers={"Retry-After": "4"})
        if get_calls == 2:
            return httpx.Response(401)
        assert request.headers["Authorization"] == "Bearer tok-new"
        return httpx.Response(200, json=_gmail_message("g-1", "thr-1"))

    client = httpx.Client(transport=httpx.MockTransport(handler))
    tokens = OAuthTokenProvider(
        token_url="https://oauth2.googleapis.com/token",
        client_id="cid",
        refresh_token="rtok",
        initial_token=AccessToken("tok-old"),
        client=client,
    )
    http = ReadOnlyHttpClient(
        tokens,
        client=client,
        retry_policy=RetryPolicy(max_retries=2, base_delay_seconds=0.5),
        sleep=slept.append,
    )
    result = GmailMailboxConnector(ACCOUNT, http).fetch_mailbox()

    assert [m.id for m in result.mailbox.value] == ["g-1"]
    assert slept == [4.0]


def test_gmail_connector_raises_on_unrefreshable_401() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(401)

    http = ReadOnlyHttpClient(
        StaticTokenProvider("tok-only"),
        client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    with pytest.raises(TokenExpiredError):
        GmailMailboxConnector(ACCOUNT, http).fetch_mailbox()


def test_gmail_connector_skips_drafts_trash_and_malformed_messages() -> None:
    nested_html = {
        "id": "g-html",
        "threadId": "thr-html",
        "labelIds": ["INBOX"],
        "internalDate": str(
            int(datetime(2026, 12, 11, 12, 0, tzinfo=UTC).timestamp() * 1000)
        ),
        "payload": {
            "mimeType": "multipart/mixed",
            "headers": [
                {"name": "From", "value": "=?utf-8?q?Ren=C3=A9?= <rene@acme.io>"},
                {"name": "To", "value": "eleanor@ashbrookgc.com"},
                {"name": "Subject", "value": "=?utf-8?q?Re:_Intro?="},
            ],
            "parts": [
                {
                    "mimeType": "multipart/alternative",
                    "parts": [
                        {
                            "mimeType": "text/html",
                            "body": {
                                "data": _b64("<p>Not right now, check back in Q2.</p>")
                            },
                        }
                    ],
                },
                {
                    "mimeType": "text/plain",
                    "filename": "notes.txt",
                    "headers": [
                        {
                            "name": "Content-Disposition",
                            "value": "attachment; filename=notes.txt",
                        }
                    ],
                    "body": {"data": _b64("Attachment text that should be ignored")},
                },
            ],
        },
    }
    raw_by_id: dict[str, dict[str, Any]] = {
        "g-html": nested_html,
        "g-draft": _gmail_message("g-draft", "thr-d", labels=["DRAFT"]),
        "g-trash": _gmail_message("g-trash", "thr-t", labels=["TRASH"]),
        "g-no-thread": {"id": "g-no-thread", "threadId": "  ", "labelIds": ["INBOX"]},
        "g-no-from": {
            "id": "g-no-from",
            "threadId": "thr-x",
            "labelIds": ["INBOX"],
            "internalDate": "1796983200000",
            "payload": {"mimeType": "text/plain", "headers": []},
        },
        "g-bad-b64": {
            "id": "g-bad-b64",
            "threadId": "thr-x",
            "labelIds": ["INBOX"],
            "internalDate": "1796983200000",
            "payload": {
                "mimeType": "text/plain",
                "headers": [{"name": "From", "value": "a@b.co"}],
                "body": {"data": "!!!not-valid-base64!!!"},
            },
        },
    }

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/messages"):
            return httpx.Response(
                200,
                json={
                    "messages": [
                        "bad-entry",
                        *({"id": msg_id} for msg_id in raw_by_id),
                    ]
                },
            )
        msg_id = request.url.path.rsplit("/", 1)[-1]
        return httpx.Response(200, json=raw_by_id[msg_id])

    http = ReadOnlyHttpClient(
        StaticTokenProvider("tok-1"),
        client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    result = GmailMailboxConnector(ACCOUNT, http).fetch_mailbox()

    assert len(result.mailbox.value) == 1
    msg = result.mailbox.value[0]
    assert msg.id == "g-html"
    assert msg.from_.emailAddress.name == "René"
    assert msg.subject == "Re: Intro"
    assert msg.body.contentType == "html"
    assert [s.message_id for s in result.skipped] == [
        None,
        "g-no-thread",
        "g-no-from",
        "g-bad-b64",
    ]


def test_gmail_connector_handles_malformed_rfc2047_header() -> None:
    msg = _gmail_message(
        "g-bad-hdr",
        "thr-hdr",
        subject="=?utf-8?b?!!!bad?=",
    )

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/messages"):
            return httpx.Response(200, json={"messages": [{"id": "g-bad-hdr"}]})
        return httpx.Response(200, json=msg)

    http = ReadOnlyHttpClient(
        StaticTokenProvider("tok-1"),
        client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    result = GmailMailboxConnector(ACCOUNT, http).fetch_mailbox()
    assert len(result.mailbox.value) == 1
    assert result.mailbox.value[0].subject == "=?utf-8?b?!!!bad?="


def test_gmail_connector_decodes_non_utf8_charset() -> None:
    latin1_data = (
        base64.urlsafe_b64encode("Café meeting confirmed.".encode("iso-8859-1"))
        .decode("ascii")
        .rstrip("=")
    )
    msg = {
        "id": "g-latin1",
        "threadId": "thr-latin1",
        "labelIds": ["INBOX"],
        "internalDate": str(
            int(datetime(2026, 12, 11, 12, 0, tzinfo=UTC).timestamp() * 1000)
        ),
        "payload": {
            "mimeType": "text/plain",
            "headers": [
                {"name": "From", "value": "luca@kindra.co"},
                {"name": "To", "value": "eleanor@ashbrookgc.com"},
                {"name": "Content-Type", "value": 'text/plain; charset="iso-8859-1"'},
            ],
            "body": {"data": latin1_data},
        },
    }

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/messages"):
            return httpx.Response(200, json={"messages": [{"id": "g-latin1"}]})
        return httpx.Response(200, json=msg)

    http = ReadOnlyHttpClient(
        StaticTokenProvider("tok-1"),
        client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    result = GmailMailboxConnector(ACCOUNT, http).fetch_mailbox()
    assert result.mailbox.value[0].body.content == "Café meeting confirmed."


def test_gmail_connector_falls_back_to_utf8_on_unusable_charset() -> None:
    msg = {
        "id": "g-hex-charset",
        "threadId": "thr-hex",
        "labelIds": ["INBOX"],
        "internalDate": str(
            int(datetime(2026, 12, 10, 9, 0, tzinfo=UTC).timestamp() * 1000)
        ),
        "payload": {
            "mimeType": "text/plain",
            "headers": [
                {"name": "From", "value": "luca@kindra.co"},
                {"name": "To", "value": "eleanor@ashbrookgc.com"},
                {"name": "Content-Type", "value": "text/plain; charset=hex"},
            ],
            "body": {"data": _b64("Fallback text")},
        },
    }

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/messages"):
            return httpx.Response(200, json={"messages": [{"id": "g-hex-charset"}]})
        return httpx.Response(200, json=msg)

    http = ReadOnlyHttpClient(
        StaticTokenProvider("tok-1"),
        client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    result = GmailMailboxConnector(ACCOUNT, http).fetch_mailbox()
    assert result.mailbox.value[0].body.content == "Fallback text"


def test_gmail_connector_handles_malformed_mime_parameters() -> None:
    msg = {
        "id": "g-bad-mime",
        "threadId": "thr-mime",
        "labelIds": ["INBOX"],
        "internalDate": str(
            int(datetime(2026, 12, 10, 9, 0, tzinfo=UTC).timestamp() * 1000)
        ),
        "payload": {
            "mimeType": "text/plain",
            "headers": [
                {"name": "From", "value": "luca@kindra.co"},
                {"name": "To", "value": "eleanor@ashbrookgc.com"},
                {
                    "name": "Content-Type",
                    "value": "text/plain; charset=utf-8\r\nX-Bad: 1",
                },
            ],
            "body": {"data": _b64("Still readable")},
        },
    }

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/messages"):
            return httpx.Response(200, json={"messages": [{"id": "g-bad-mime"}]})
        return httpx.Response(200, json=msg)

    http = ReadOnlyHttpClient(
        StaticTokenProvider("tok-1"),
        client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    result = GmailMailboxConnector(ACCOUNT, http).fetch_mailbox()
    assert result.mailbox.value[0].body.content == "Still readable"


def test_gmail_connector_decodes_folded_content_type_charset() -> None:
    latin1_b64 = (
        base64.urlsafe_b64encode("Café".encode("iso-8859-1"))
        .decode("ascii")
        .rstrip("=")
    )
    msg = {
        "id": "g-folded-ct",
        "threadId": "thr-folded",
        "labelIds": ["INBOX"],
        "internalDate": str(
            int(datetime(2026, 12, 10, 9, 0, tzinfo=UTC).timestamp() * 1000)
        ),
        "payload": {
            "mimeType": "text/plain",
            "headers": [
                {"name": "From", "value": "luca@kindra.co"},
                {"name": "To", "value": "eleanor@ashbrookgc.com"},
                {
                    "name": "Content-Type",
                    "value": "text/plain;\r\n charset=iso-8859-1",
                },
            ],
            "body": {"data": latin1_b64},
        },
    }

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/messages"):
            return httpx.Response(200, json={"messages": [{"id": "g-folded-ct"}]})
        return httpx.Response(200, json=msg)

    http = ReadOnlyHttpClient(
        StaticTokenProvider("tok-1"),
        client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    result = GmailMailboxConnector(ACCOUNT, http).fetch_mailbox()
    assert result.mailbox.value[0].body.content == "Café"


def test_gmail_connector_uses_date_header_for_sent_time() -> None:
    delivered = datetime(2026, 12, 14, 1, 0, tzinfo=UTC)
    msg = {
        "id": "g-delayed",
        "threadId": "thr-delayed",
        "labelIds": ["INBOX"],
        "internalDate": str(int(delivered.timestamp() * 1000)),
        "payload": {
            "mimeType": "text/plain",
            "headers": [
                {"name": "From", "value": "luca@kindra.co"},
                {"name": "To", "value": "eleanor@ashbrookgc.com"},
                {"name": "Date", "value": "Sun, 13 Dec 2026 23:30:00 +0000"},
            ],
            "body": {"data": _b64("Sent on the 13th, delivered on the 14th.")},
        },
    }

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/messages"):
            return httpx.Response(200, json={"messages": [{"id": "g-delayed"}]})
        return httpx.Response(200, json=msg)

    http = ReadOnlyHttpClient(
        StaticTokenProvider("tok-1"),
        client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    result = GmailMailboxConnector(ACCOUNT, http).fetch_mailbox()
    synced = result.mailbox.value[0]
    assert synced.sentDateTime == datetime(2026, 12, 13, 23, 30, tzinfo=UTC)
    assert synced.receivedDateTime == delivered


def test_gmail_connector_falls_back_to_internal_date_on_out_of_range_date_header() -> (
    None
):
    delivered = datetime(2026, 12, 14, 1, 0, tzinfo=UTC)
    msg = {
        "id": "g-overflow-date",
        "threadId": "thr-overflow",
        "labelIds": ["INBOX"],
        "internalDate": str(int(delivered.timestamp() * 1000)),
        "payload": {
            "mimeType": "text/plain",
            "headers": [
                {"name": "From", "value": "luca@kindra.co"},
                {"name": "To", "value": "eleanor@ashbrookgc.com"},
                {"name": "Date", "value": "Fri, 31 Dec 9999 23:30:00 -0500"},
            ],
            "body": {"data": _b64("Valid body with extreme Date header")},
        },
    }

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/messages"):
            return httpx.Response(200, json={"messages": [{"id": "g-overflow-date"}]})
        return httpx.Response(200, json=msg)

    http = ReadOnlyHttpClient(
        StaticTokenProvider("tok-1"),
        client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    result = GmailMailboxConnector(ACCOUNT, http).fetch_mailbox()
    synced = result.mailbox.value[0]
    assert synced.sentDateTime == delivered
    assert synced.receivedDateTime == delivered


def test_gmail_connector_rejects_boolean_internal_date_and_quotes_message_id() -> None:
    requested_paths: list[str] = []
    raw_bool_date = {
        "id": "../odd",
        "threadId": "thr-odd",
        "labelIds": ["INBOX"],
        "internalDate": True,
        "payload": {
            "mimeType": "text/plain",
            "headers": [
                {"name": "From", "value": "luca@kindra.co"},
                {"name": "To", "value": "eleanor@ashbrookgc.com"},
            ],
            "body": {"data": _b64("Body")},
        },
    }

    def handler(request: httpx.Request) -> httpx.Response:
        requested_paths.append(request.url.raw_path.decode("ascii"))
        if request.url.path.endswith("/messages"):
            return httpx.Response(200, json={"messages": [{"id": "../odd"}]})
        return httpx.Response(200, json=raw_bool_date)

    http = ReadOnlyHttpClient(
        StaticTokenProvider("tok-1"),
        client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    result = GmailMailboxConnector(ACCOUNT, http).fetch_mailbox()
    assert any("..%2Fodd" in path for path in requested_paths)
    assert result.mailbox.value == []
    assert [(s.message_id, s.reason) for s in result.skipped] == [
        ("../odd", "Missing or invalid message timestamp")
    ]


def test_gmail_thread_identity_and_assessment_pipeline() -> None:
    def fetch_box(account: MailboxAccount, items: list[dict[str, Any]]) -> Any:
        by_id = {item["id"]: item for item in items}

        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path.endswith("/messages"):
                return httpx.Response(
                    200, json={"messages": [{"id": mid} for mid in by_id]}
                )
            return httpx.Response(200, json=by_id[request.url.path.rsplit("/", 1)[-1]])

        http = ReadOnlyHttpClient(
            StaticTokenProvider("tok-1"),
            client=httpx.Client(transport=httpx.MockTransport(handler)),
        )
        return GmailMailboxConnector(account, http).fetch_mailbox().mailbox

    other_account = MailboxAccount(
        user_id="usr_marcus",
        email="marcus@ashbrookgc.com",
        display_name="Marcus Bell",
    )
    box_a = fetch_box(
        ACCOUNT,
        [
            _gmail_message("g-1", "18c1a2b3c4d5e6f7"),
            _gmail_message(
                "g-2",
                "18c1a2b3c4d5e6f7",
                labels=["INBOX"],
                from_header="Luca Mancini <luca@kindra.co>",
                to_header="Eleanor Whitcombe <eleanor@ashbrookgc.com>",
                plain_body="Happy to talk — what times work?",
                sent_at=datetime(2026, 12, 11, 10, 0, tzinfo=UTC),
            ),
        ],
    )
    box_b = fetch_box(
        other_account,
        [
            _gmail_message(
                "g-3",
                "18c1a2b3c4d5e6f7",
                from_header="Marcus Bell <marcus@ashbrookgc.com>",
                to_header="Sam Other <sam@otherco.io>",
            )
        ],
    )
    dataset = Dataset(
        mailbox=MailboxExport(
            exported_at=datetime(2026, 12, 13, tzinfo=UTC),
            mailboxes=[box_a, box_b],
        ),
        crm=CRMExport(
            exported_at=datetime(2026, 12, 13, tzinfo=UTC),
            source="none",
            companies=[],
        ),
        signals=SignalExport(as_of=date(2026, 12, 13), signals=[]),
        team=Team(
            lender=Lender(
                name="Ashbrook Growth Capital",
                domain="ashbrookgc.com",
                today=date(2026, 12, 13),
            ),
            users=[
                TeamMember(
                    user_id=acc.user_id,
                    name=acc.display_name,
                    email=acc.email,
                    title="",
                    office="",
                    phone="",
                    sectors=[],
                    signature="",
                    knows_vc_partners=[],
                )
                for acc in (ACCOUNT, other_account)
            ],
            vc_firms=[],
        ),
    )

    ids = dataset.thread_ids_by_mailbox()
    assert len(set(ids.values())) == 2
    assert all(public_id.startswith("~") for public_id in ids.values())

    assessments = {
        a.owner_id: a for a in assess(dataset, as_of=date(2026, 12, 13), rules=Rules())
    }
    assert assessments["usr_eleanor"].status == "live"
    assert assessments["usr_marcus"].status == "awaiting_reply"
