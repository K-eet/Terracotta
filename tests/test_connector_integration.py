import base64
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

import api.main as api_main
from api.main import app, get_dataset
from terracotta.agent import assess
from terracotta.connectors import (
    ConfigurationError,
    build_connector_from_env,
    load_dataset_from_env,
)
from terracotta.contracts import Rules


def _b64(text: str) -> str:
    return base64.urlsafe_b64encode(text.encode("utf-8")).decode("ascii").rstrip("=")


def test_load_dataset_from_env_defaults_to_synthetic() -> None:
    dataset = load_dataset_from_env({})
    assert len(dataset.team.users) == 10
    assert len(dataset.thread_ids_by_mailbox()) == 250


def test_load_dataset_from_env_rejects_invalid_source_and_since() -> None:
    with pytest.raises(ConfigurationError, match="TERRACOTTA_MAILBOX_SOURCE"):
        load_dataset_from_env({"TERRACOTTA_MAILBOX_SOURCE": "imap"})

    with pytest.raises(ConfigurationError, match="TERRACOTTA_SYNC_SINCE"):
        load_dataset_from_env(
            {
                "TERRACOTTA_MAILBOX_SOURCE": "graph",
                "TERRACOTTA_OWNER_EMAIL": "eleanor@ashbrookgc.com",
                "TERRACOTTA_GRAPH_ACCESS_TOKEN": "tok-1",
                "TERRACOTTA_SYNC_SINCE": "not-a-date",
            }
        )


def test_build_connector_from_env_requires_credentials_without_leaking_values() -> None:
    with pytest.raises(ConfigurationError) as exc_info:
        build_connector_from_env(
            {
                "TERRACOTTA_MAILBOX_SOURCE": "gmail",
                "TERRACOTTA_OWNER_EMAIL": "eleanor@ashbrookgc.com",
                "TERRACOTTA_GMAIL_REFRESH_TOKEN": "super-secret-refresh-token",
            }
        )
    assert "TERRACOTTA_GMAIL_CLIENT_ID" in str(exc_info.value)
    assert "super-secret-refresh-token" not in str(exc_info.value)

    with pytest.raises(ConfigurationError) as secret_exc:
        build_connector_from_env(
            {
                "TERRACOTTA_MAILBOX_SOURCE": "gmail",
                "TERRACOTTA_OWNER_EMAIL": "eleanor@ashbrookgc.com",
                "TERRACOTTA_GMAIL_CLIENT_ID": "gmail-client-id",
                "TERRACOTTA_GMAIL_REFRESH_TOKEN": "super-secret-refresh-token",
            }
        )
    assert "TERRACOTTA_GMAIL_CLIENT_SECRET" in str(secret_exc.value)
    assert "super-secret-refresh-token" not in str(secret_exc.value)


def test_load_dataset_from_env_rejects_missing_data_dir() -> None:
    missing_path = "/nonexistent/terracotta-data-dir"
    with pytest.raises(ConfigurationError, match="TERRACOTTA_DATA_DIR") as exc_info:
        load_dataset_from_env(
            {
                "TERRACOTTA_MAILBOX_SOURCE": "gmail",
                "TERRACOTTA_OWNER_EMAIL": "eleanor@ashbrookgc.com",
                "TERRACOTTA_GMAIL_ACCESS_TOKEN": "tok-1",
                "TERRACOTTA_DATA_DIR": missing_path,
            },
            client=httpx.Client(
                transport=httpx.MockTransport(
                    lambda request: httpx.Response(200, json={"messages": []})
                )
            ),
        )
    assert missing_path not in str(exc_info.value)


def test_load_dataset_from_env_graph_end_to_end_with_api(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/mailFolders/inbox"):
            return httpx.Response(
                200,
                json={"id": "f-in", "displayName": "Inbox", "wellKnownName": "inbox"},
            )
        if path.endswith("/mailFolders/sentitems"):
            return httpx.Response(
                200,
                json={
                    "id": "f-sent",
                    "displayName": "Sent Items",
                    "wellKnownName": "sentitems",
                },
            )
        if path.endswith("/mailFolders/inbox/messages"):
            return httpx.Response(200, json={"value": []})
        if path.endswith("/mailFolders/sentitems/messages"):
            return httpx.Response(
                200,
                json={
                    "value": [
                        {
                            "id": "m-1",
                            "@odata.type": "#microsoft.graph.message",
                            "conversationId": "graph-conv-1",
                            "parentFolderId": "f-sent",
                            "isDraft": False,
                            "subject": "Growth debt intro",
                            "sentDateTime": "2026-12-01T10:00:00Z",
                            "receivedDateTime": "2026-12-01T10:00:00Z",
                            "body": {
                                "contentType": "text",
                                "content": "Would love to introduce Ashbrook.",
                            },
                            "from": {
                                "emailAddress": {
                                    "name": "Eleanor Vance",
                                    "address": "eleanor@ashbrookgc.com",
                                }
                            },
                            "toRecipients": [
                                {
                                    "emailAddress": {
                                        "name": "Founder",
                                        "address": "founder@kindra.co",
                                    }
                                }
                            ],
                            "ccRecipients": [],
                        }
                    ]
                },
            )
        return httpx.Response(404)

    dataset = load_dataset_from_env(
        {
            "TERRACOTTA_MAILBOX_SOURCE": "graph",
            "TERRACOTTA_OWNER_EMAIL": "eleanor@ashbrookgc.com",
            "TERRACOTTA_OWNER_ID": "usr_eleanor",
            "TERRACOTTA_OWNER_NAME": "Eleanor Vance",
            "TERRACOTTA_GRAPH_ACCESS_TOKEN": "tok-graph",
        },
        client=httpx.Client(transport=httpx.MockTransport(handler)),
    )

    assessments = assess(
        dataset, as_of=datetime(2026, 12, 13, tzinfo=UTC).date(), rules=Rules()
    )
    assert len(assessments) == 1
    assert assessments[0].thread_id == "graph-conv-1"
    assert assessments[0].status == "awaiting_reply"

    get_dataset.cache_clear()
    monkeypatch.setenv("TERRACOTTA_MAILBOX_SOURCE", "graph")
    monkeypatch.setattr(api_main, "load_dataset_from_env", lambda: dataset)
    try:
        client = TestClient(app)
        demo = client.get("/api/demo")
        assert demo.status_code == 200
        assert demo.json()["source"] == "graph"
        assert demo.json()["thread_count"] == 1
        threads = client.get("/api/threads")
        assert threads.status_code == 200
        assert [t["thread_id"] for t in threads.json()] == ["graph-conv-1"]
    finally:
        get_dataset.cache_clear()


def test_load_dataset_from_env_gmail_end_to_end() -> None:
    sent_ms = str(int(datetime(2026, 12, 2, 11, 0, tzinfo=UTC).timestamp() * 1000))
    reply_ms = str(int(datetime(2026, 12, 3, 14, 0, tzinfo=UTC).timestamp() * 1000))
    messages: dict[str, dict[str, Any]] = {
        "g-1": {
            "id": "g-1",
            "threadId": "gmail-thr-1",
            "labelIds": ["SENT"],
            "internalDate": sent_ms,
            "payload": {
                "mimeType": "text/plain",
                "headers": [
                    {"name": "Subject", "value": "Intro"},
                    {"name": "From", "value": "eleanor@ashbrookgc.com"},
                    {"name": "To", "value": "founder@kindra.co"},
                ],
                "body": {"data": _b64("Keen to connect.")},
            },
        },
        "g-2": {
            "id": "g-2",
            "threadId": "gmail-thr-1",
            "labelIds": ["INBOX"],
            "internalDate": reply_ms,
            "payload": {
                "mimeType": "text/plain",
                "headers": [
                    {"name": "Subject", "value": "Re: Intro"},
                    {"name": "From", "value": "founder@kindra.co"},
                    {"name": "To", "value": "eleanor@ashbrookgc.com"},
                ],
                "body": {"data": _b64("Happy to chat next week about growth debt.")},
            },
        },
    }

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/messages"):
            return httpx.Response(
                200, json={"messages": [{"id": "g-1"}, {"id": "g-2"}]}
            )
        msg_id = request.url.path.rsplit("/", 1)[-1]
        return httpx.Response(200, json=messages[msg_id])

    dataset = load_dataset_from_env(
        {
            "TERRACOTTA_MAILBOX_SOURCE": "gmail",
            "TERRACOTTA_OWNER_EMAIL": "eleanor@ashbrookgc.com",
            "TERRACOTTA_OWNER_ID": "usr_eleanor",
            "TERRACOTTA_GMAIL_ACCESS_TOKEN": "tok-gmail",
            "TERRACOTTA_SYNC_SINCE": "2026-12-01",
        },
        client=httpx.Client(transport=httpx.MockTransport(handler)),
    )

    assessments = assess(
        dataset, as_of=datetime(2026, 12, 13, tzinfo=UTC).date(), rules=Rules()
    )
    assert len(assessments) == 1
    assert assessments[0].thread_id == "gmail-thr-1"
    assert assessments[0].status == "live"


def test_personal_gmail_owner_keeps_external_gmail_contacts() -> None:
    sent_ms = str(int(datetime(2026, 12, 2, 11, 0, tzinfo=UTC).timestamp() * 1000))
    msg = {
        "id": "g-personal",
        "threadId": "gmail-personal-1",
        "labelIds": ["SENT"],
        "internalDate": sent_ms,
        "payload": {
            "mimeType": "text/plain",
            "headers": [
                {"name": "Subject", "value": "Quick intro"},
                {"name": "From", "value": "owner@gmail.com"},
                {"name": "To", "value": "prospect@gmail.com"},
            ],
            "body": {"data": _b64("Would love to chat next week.")},
        },
    }

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/messages"):
            return httpx.Response(200, json={"messages": [{"id": "g-personal"}]})
        return httpx.Response(200, json=msg)

    dataset = load_dataset_from_env(
        {
            "TERRACOTTA_MAILBOX_SOURCE": "gmail",
            "TERRACOTTA_OWNER_EMAIL": "owner@gmail.com",
            "TERRACOTTA_GMAIL_ACCESS_TOKEN": "tok-gmail",
        },
        client=httpx.Client(transport=httpx.MockTransport(handler)),
    )

    assert dataset.team.lender.domain == "localhost.invalid"
    assessments = assess(
        dataset, as_of=datetime(2026, 12, 13, tzinfo=UTC).date(), rules=Rules()
    )
    assert assessments[0].contact_email == "prospect@gmail.com"


def test_api_returns_503_when_live_connector_config_is_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    get_dataset.cache_clear()
    monkeypatch.setenv("TERRACOTTA_MAILBOX_SOURCE", "graph")
    monkeypatch.delenv("TERRACOTTA_OWNER_EMAIL", raising=False)
    monkeypatch.delenv("TERRACOTTA_GRAPH_ACCESS_TOKEN", raising=False)
    monkeypatch.delenv("TERRACOTTA_GRAPH_REFRESH_TOKEN", raising=False)
    try:
        client = TestClient(app)
        response = client.get("/api/demo")
        assert response.status_code == 503
        assert "TERRACOTTA_OWNER_EMAIL" in response.json()["detail"]
    finally:
        get_dataset.cache_clear()


def test_gmail_reports_all_refresh_credentials_when_none_are_configured() -> None:
    with pytest.raises(ConfigurationError) as error:
        build_connector_from_env(
            {
                "TERRACOTTA_MAILBOX_SOURCE": "gmail",
                "TERRACOTTA_OWNER_EMAIL": "reviewer@example.invalid",
            }
        )

    assert "TERRACOTTA_GMAIL_ACCESS_TOKEN" in str(error.value)
    assert "TERRACOTTA_GMAIL_CLIENT_ID" in str(error.value)
    assert "TERRACOTTA_GMAIL_REFRESH_TOKEN" in str(error.value)
    assert "TERRACOTTA_GMAIL_CLIENT_SECRET" in str(error.value)
