from datetime import UTC, date, datetime
from typing import Any

import httpx
import pytest

from terracotta.agent import assess
from terracotta.connectors import (
    GRAPH_BASE_URL,
    AccessToken,
    ConnectorError,
    GraphMailboxConnector,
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


def _graph_message(
    msg_id: str,
    conversation_id: str,
    *,
    folder_id: str = "folder-sent",
    sender_email: str = "eleanor@ashbrookgc.com",
    sender_name: str = "Eleanor Whitcombe",
    to_email: str = "luca@kindra.co",
    to_name: str = "Luca Mancini",
    subject: str = "Ashbrook <> Kindra",
    body_content: str = "Would love to introduce Ashbrook Growth Capital.",
    sent_at: str = "2026-12-10T09:00:00Z",
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "@odata.type": "#microsoft.graph.message",
        "id": msg_id,
        "conversationId": conversation_id,
        "parentFolderId": folder_id,
        "subject": subject,
        "body": {"contentType": "text", "content": body_content},
        "sentDateTime": sent_at,
        "receivedDateTime": sent_at,
        "sender": {"emailAddress": {"name": sender_name, "address": sender_email}},
        "from": {"emailAddress": {"name": sender_name, "address": sender_email}},
        "toRecipients": [{"emailAddress": {"name": to_name, "address": to_email}}],
        "ccRecipients": [],
        "isDraft": False,
    }
    if extra:
        payload.update(extra)
    return payload


def _folder_response(path: str) -> httpx.Response | None:
    if path.endswith("/mailFolders/inbox"):
        return httpx.Response(200, json={"id": "folder-inbox", "displayName": "Inbox"})
    if path.endswith("/mailFolders/sentitems"):
        return httpx.Response(
            200, json={"id": "folder-sent", "displayName": "Sent Items"}
        )
    return None


def test_graph_connector_paginates_next_link_and_applies_since_filter() -> None:
    requests_seen: list[tuple[str, dict[str, str]]] = []
    page2_url = f"{GRAPH_BASE_URL}/me/mailFolders/inbox/messages?$skiptoken=page-2"

    def handler(request: httpx.Request) -> httpx.Response:
        if folder := _folder_response(request.url.path):
            return folder
        requests_seen.append((str(request.url), dict(request.url.params)))
        if request.url.path.endswith("/mailFolders/sentitems/messages"):
            return httpx.Response(
                200, json={"value": [_graph_message("m-1", "conv-1")]}
            )
        if request.url.params.get("$skiptoken") == "page-2":
            return httpx.Response(
                200,
                json={
                    "value": [
                        _graph_message(
                            "m-2",
                            "conv-1",
                            folder_id="folder-inbox",
                            sender_email="luca@kindra.co",
                            sender_name="Luca Mancini",
                            to_email="eleanor@ashbrookgc.com",
                            to_name="Eleanor Whitcombe",
                            body_content="Happy to chat next week?",
                            sent_at="2026-12-11T10:00:00Z",
                        )
                    ]
                },
            )
        return httpx.Response(
            200,
            json={
                "value": [],
                "@odata.nextLink": page2_url,
            },
        )

    http = ReadOnlyHttpClient(
        StaticTokenProvider("tok-1"),
        client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    connector = GraphMailboxConnector(ACCOUNT, http, page_size=1)
    result = connector.fetch_mailbox(since=datetime(2026, 12, 1, tzinfo=UTC))

    assert result.provider == "graph"
    assert result.skipped == ()
    assert [m.id for m in result.mailbox.value] == ["m-2", "m-1"]
    assert {f.wellKnownName: f.id for f in result.mailbox.mailFolders} == {
        "inbox": "folder-inbox",
        "sentitems": "folder-sent",
    }
    assert all(
        "/mailFolders/inbox/messages" in url or "/mailFolders/sentitems/messages" in url
        for url, _ in requests_seen
    )
    assert requests_seen[0][1]["$filter"] == "receivedDateTime ge 2026-12-01T00:00:00Z"
    assert requests_seen[1][0] == page2_url


def test_graph_connector_excludes_delayed_mail_sent_before_since() -> None:
    delayed = _graph_message(
        "m-delayed",
        "conv-old",
        folder_id="folder-inbox",
        sent_at="2026-11-30T23:00:00Z",
        extra={"receivedDateTime": "2026-12-01T01:00:00Z"},
    )
    recent = _graph_message(
        "m-recent",
        "conv-new",
        folder_id="folder-inbox",
        sent_at="2026-12-01T01:00:00Z",
    )

    def handler(request: httpx.Request) -> httpx.Response:
        if folder := _folder_response(request.url.path):
            return folder
        if request.url.path.endswith("/mailFolders/sentitems/messages"):
            return httpx.Response(200, json={"value": []})
        return httpx.Response(200, json={"value": [delayed, recent]})

    http = ReadOnlyHttpClient(
        StaticTokenProvider("tok-1"),
        client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    result = GraphMailboxConnector(ACCOUNT, http).fetch_mailbox(
        since=datetime(2026, 12, 1, 0, 0, tzinfo=UTC)
    )
    assert [m.id for m in result.mailbox.value] == ["m-recent"]


def test_graph_connector_detects_pagination_loop() -> None:
    loop_url = f"{GRAPH_BASE_URL}/me/messages?$skiptoken=same"

    def handler(request: httpx.Request) -> httpx.Response:
        if folder := _folder_response(request.url.path):
            return folder
        return httpx.Response(200, json={"value": [], "@odata.nextLink": loop_url})

    http = ReadOnlyHttpClient(
        StaticTokenProvider("tok-1"),
        client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    connector = GraphMailboxConnector(ACCOUNT, http)

    with pytest.raises(ConnectorError, match="pagination loop"):
        connector.fetch_mailbox()


def test_graph_connector_retries_throttling_and_refreshes_expired_token() -> None:
    slept: list[float] = []
    message_calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal message_calls
        if request.url.path.endswith("/token"):
            return httpx.Response(
                200, json={"access_token": "tok-new", "expires_in": 3600}
            )
        if folder := _folder_response(request.url.path):
            return folder
        message_calls += 1
        if message_calls == 1:
            return httpx.Response(429, headers={"Retry-After": "2"})
        if message_calls == 2:
            return httpx.Response(401)
        assert request.headers["Authorization"] == "Bearer tok-new"
        return httpx.Response(200, json={"value": [_graph_message("m-1", "conv-1")]})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    tokens = OAuthTokenProvider(
        token_url="https://login.microsoftonline.com/common/oauth2/v2.0/token",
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
    result = GraphMailboxConnector(ACCOUNT, http).fetch_mailbox()

    assert [m.id for m in result.mailbox.value] == ["m-1"]
    assert slept == [2.0]


def test_graph_connector_raises_on_unrefreshable_401() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if folder := _folder_response(request.url.path):
            return folder
        return httpx.Response(401)

    http = ReadOnlyHttpClient(
        StaticTokenProvider("tok-only"),
        client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    with pytest.raises(TokenExpiredError):
        GraphMailboxConnector(ACCOUNT, http).fetch_mailbox()


def test_graph_connector_skips_drafts_and_malformed_messages() -> None:
    malformed_batch: list[Any] = [
        _graph_message("m-valid", "conv-valid"),
        _graph_message("m-draft", "conv-draft", extra={"isDraft": True}),
        "not-a-dict",
        {"id": "m-no-conv", "conversationId": "   "},
        _graph_message("m-no-from", "conv-x", extra={"from": {}}),
        _graph_message(
            "m-bad-date",
            "conv-x",
            extra={"sentDateTime": "not-a-date", "receivedDateTime": "not-a-date"},
        ),
        _graph_message("m-no-body", "conv-x", extra={"body": None}),
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        if folder := _folder_response(request.url.path):
            return folder
        if request.url.path.endswith("/mailFolders/sentitems/messages"):
            return httpx.Response(200, json={"value": []})
        return httpx.Response(200, json={"value": malformed_batch})

    http = ReadOnlyHttpClient(
        StaticTokenProvider("tok-1"),
        client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    result = GraphMailboxConnector(ACCOUNT, http).fetch_mailbox()

    assert [m.id for m in result.mailbox.value] == ["m-valid"]
    assert [item.message_id for item in result.skipped] == [
        None,
        "m-no-conv",
        "m-no-from",
        "m-bad-date",
        "m-no-body",
    ]


def test_graph_thread_identity_and_assessment_pipeline() -> None:
    event_msg = _graph_message(
        "m-event",
        "shared-conv",
        folder_id="folder-sent",
        extra={
            "@odata.type": "#microsoft.graph.eventMessage",
            "meetingMessageType": "meetingRequest",
            "startDateTime": {
                "dateTime": "2026-12-20T09:00:00.0000000",
                "timeZone": "America/New_York",
            },
            "endDateTime": {
                "dateTime": "2026-12-20T09:30:00.0000000",
                "timeZone": "America/New_York",
            },
        },
    )

    def make_connector(account: MailboxAccount, messages: list[dict[str, Any]]) -> Any:
        def handler(request: httpx.Request) -> httpx.Response:
            if folder := _folder_response(request.url.path):
                return folder
            return httpx.Response(200, json={"value": messages})

        http = ReadOnlyHttpClient(
            StaticTokenProvider("tok-1"),
            client=httpx.Client(transport=httpx.MockTransport(handler)),
        )
        return GraphMailboxConnector(account, http).fetch_mailbox().mailbox

    other_account = MailboxAccount(
        user_id="usr_marcus",
        email="marcus@ashbrookgc.com",
        display_name="Marcus Bell",
    )
    box_a = make_connector(ACCOUNT, [event_msg])
    box_b = make_connector(
        other_account,
        [
            _graph_message(
                "m-other",
                "shared-conv",
                sender_email="marcus@ashbrookgc.com",
                sender_name="Marcus Bell",
                to_email="ceo@otherco.io",
                to_name="Sam Other",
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
    assert assessments["usr_eleanor"].status == "meeting_booked"
    assert assessments["usr_eleanor"].extracted.meeting == datetime(
        2026, 12, 20, 14, 0, tzinfo=UTC
    )
    assert assessments["usr_marcus"].status == "awaiting_reply"


def test_graph_connector_ignores_invalid_timezone_key_without_aborting() -> None:
    bad_tz_event = _graph_message(
        "m-bad-tz",
        "conv-tz",
        folder_id="folder-inbox",
        extra={
            "@odata.type": "#microsoft.graph.eventMessage",
            "meetingMessageType": "meetingRequest",
            "startDateTime": {
                "dateTime": "2026-12-20T09:00:00",
                "timeZone": "../invalid",
            },
        },
    )

    def handler(request: httpx.Request) -> httpx.Response:
        if folder := _folder_response(request.url.path):
            return folder
        if request.url.path.endswith("/mailFolders/sentitems/messages"):
            return httpx.Response(200, json={"value": []})
        return httpx.Response(200, json={"value": [bad_tz_event]})

    http = ReadOnlyHttpClient(
        StaticTokenProvider("tok-1"),
        client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    result = GraphMailboxConnector(ACCOUNT, http).fetch_mailbox()
    assert len(result.mailbox.value) == 1
    assert result.mailbox.value[0].startDateTime is None


def test_graph_connector_requests_utc_timezone_header() -> None:
    prefer_headers: list[str | None] = []
    page2_url = f"{GRAPH_BASE_URL}/me/mailFolders/inbox/messages?$skiptoken=p2"

    def handler(request: httpx.Request) -> httpx.Response:
        if folder := _folder_response(request.url.path):
            return folder
        if request.url.path.endswith("/mailFolders/sentitems/messages"):
            prefer_headers.append(request.headers.get("prefer"))
            return httpx.Response(200, json={"value": []})
        prefer_headers.append(request.headers.get("prefer"))
        if str(request.url) == page2_url:
            return httpx.Response(200, json={"value": []})
        return httpx.Response(200, json={"value": [], "@odata.nextLink": page2_url})

    http = ReadOnlyHttpClient(
        StaticTokenProvider("tok-1"),
        client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    GraphMailboxConnector(ACCOUNT, http).fetch_mailbox()
    assert prefer_headers == [
        'outlook.timezone="UTC"',
        'outlook.timezone="UTC"',
        'outlook.timezone="UTC"',
    ]


@pytest.mark.parametrize(
    "bad_next_link",
    [
        "https://evil.example/v1.0/me/mailFolders/inbox/messages?$skiptoken=2",
        "http://graph.microsoft.com/v1.0/me/mailFolders/inbox/messages?$skiptoken=2",
    ],
)
def test_graph_connector_rejects_cross_origin_next_link(bad_next_link: str) -> None:
    requested_urls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested_urls.append(str(request.url))
        if folder := _folder_response(request.url.path):
            return folder
        return httpx.Response(200, json={"value": [], "@odata.nextLink": bad_next_link})

    http = ReadOnlyHttpClient(
        StaticTokenProvider("secret-bearer"),
        client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    with pytest.raises(ConnectorError, match="origin"):
        GraphMailboxConnector(ACCOUNT, http).fetch_mailbox()
    assert bad_next_link not in requested_urls
