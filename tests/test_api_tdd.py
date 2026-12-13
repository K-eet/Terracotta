from collections.abc import Iterator
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from httpx import Response

from api.main import (
    app,
    get_assessment_source,
    get_draft_source,
    get_repository,
    get_thread_context_source,
)
from api.repository import SQLiteRepository
from terracotta.contracts import (
    Draft,
    Evidence,
    NextAction,
    Rules,
    ThreadAssessment,
    ThreadContext,
)
from terracotta.dataset import Dataset, TeamMember


def assert_status(response: Response, expected: int) -> None:
    assert response.status_code == expected, response.text


@pytest.fixture
def assessment_rules() -> list[Rules]:
    return []


@pytest.fixture
def client(
    tmp_path: Path, dataset: Dataset, assessment_rules: list[Rules]
) -> Iterator[TestClient]:
    owner, other = dataset.team.users[:2]
    threads = [
        ThreadAssessment(
            thread_id=thread_id,
            owner_id=owner_id,
            company_id=company_id,
            company_name="Acme",
            company_domain="acme.test",
            status="awaiting_reply",
            next_action=NextAction(
                action="follow_up", due_date=due, reason="No reply yet"
            ),
            evidence=[
                Evidence(
                    kind="message", source_id="message-1", excerpt="Earlier outreach"
                )
            ],
        )
        for thread_id, owner_id, company_id, due in [
            ("today", owner.user_id, "C1", date(2026, 12, 13)),
            ("future", owner.user_id, "C1", date(2026, 12, 14)),
            ("oldest", owner.user_id, "C1", date(2026, 12, 8)),
            ("newer", owner.user_id, "C1", date(2026, 12, 11)),
            ("other", other.user_id, "C2", date(2026, 12, 10)),
        ]
    ]
    repository = SQLiteRepository(tmp_path / "test.sqlite3")

    def assessments(rules: Rules) -> list[ThreadAssessment]:
        assessment_rules.append(rules)
        return threads

    def draft_source(
        thread: ThreadAssessment, context: ThreadContext, user: TeamMember
    ) -> Draft:
        return Draft(
            thread_id=thread.thread_id,
            owner_id=user.user_id,
            subject=f"Re: {context.subject}",
            body="Hello",
        )

    app.dependency_overrides[get_repository] = lambda: repository
    app.dependency_overrides[get_assessment_source] = lambda: assessments
    app.dependency_overrides[get_draft_source] = lambda: draft_source
    app.dependency_overrides[get_thread_context_source] = lambda: (
        lambda thread: ThreadContext(subject="Earlier outreach", messages=())
    )
    try:
        with TestClient(app) as test_client:
            yield test_client
    finally:
        del app.dependency_overrides[get_repository]
        del app.dependency_overrides[get_assessment_source]
        del app.dependency_overrides[get_draft_source]
        del app.dependency_overrides[get_thread_context_source]


def test_owner_queue_due_today_or_earlier_sorted_overdue_first(
    client: TestClient, dataset: Dataset
) -> None:
    response = client.get(f"/api/queue/{dataset.team.users[0].user_id}")
    assert_status(response, 200)
    assert [row["thread_id"] for row in response.json()] == ["oldest", "newer", "today"]


def test_pipeline_supports_owner_and_status_filters(
    client: TestClient, dataset: Dataset
) -> None:
    owner = dataset.team.users[1]
    response = client.get(
        "/api/threads", params={"owner_id": owner.user_id, "status": "awaiting_reply"}
    )
    assert_status(response, 200)
    assert [row["thread_id"] for row in response.json()] == ["other"]
    empty = client.get("/api/threads", params={"status": "declined"})
    assert_status(empty, 200)
    assert empty.json() == []


def test_conflicts_group_duplicate_company_records_by_domain(
    client: TestClient, dataset: Dataset
) -> None:
    response = client.get("/api/conflicts")
    assert_status(response, 200)
    (conflict,) = response.json()
    assert conflict["company_domain"] == "acme.test"
    assert set(conflict["owner_ids"]) == {
        user.user_id for user in dataset.team.users[:2]
    }
    assert set(conflict["thread_ids"]) == {
        "today",
        "future",
        "oldest",
        "newer",
        "other",
    }


def test_thread_detail_includes_evidence_and_unknown_thread_is_404(
    client: TestClient,
) -> None:
    response = client.get("/api/threads/today")
    assert_status(response, 200)
    assert response.json()["evidence"][0]["source_id"] == "message-1"
    assert_status(client.get("/api/threads/missing"), 404)


def test_owner_list_comes_from_team_export(
    client: TestClient, dataset: Dataset
) -> None:
    response = client.get("/api/owners")
    assert_status(response, 200)
    assert {row["user_id"] for row in response.json()} == {
        user.user_id for user in dataset.team.users
    }


def test_rules_are_editable_persisted_and_used(
    client: TestClient, dataset: Dataset, assessment_rules: list[Rules]
) -> None:
    assert_status(client.get("/api/rules"), 200)
    rules = Rules(follow_up_working_days=5)
    payload = rules.model_dump(mode="json")
    assert_status(client.put("/api/rules", json=payload), 200)
    saved = client.get("/api/rules")
    assert_status(saved, 200)
    assert saved.json() == payload
    assert_status(client.get(f"/api/queue/{dataset.team.users[0].user_id}"), 200)
    assert assessment_rules[-1] == rules


@pytest.mark.parametrize("review_state", ["approved", "dismissed"])
def test_only_owner_can_review_without_sending(
    client: TestClient, dataset: Dataset, review_state: str
) -> None:
    owner, other = dataset.team.users[:2]
    path = "/api/threads/today/draft"
    params = {"owner_id": owner.user_id}
    missing = client.get(path, params=params)
    assert_status(missing, 200)
    assert missing.json() is None
    assert_status(client.get(path, params={"owner_id": other.user_id}), 403)
    draft = client.post(path, params={"owner_id": owner.user_id})
    assert_status(draft, 200)
    assert draft.json()["state"] == "pending"
    forbidden = client.patch(
        path, json={"owner_id": other.user_id, "state": review_state}
    )
    assert_status(forbidden, 403)
    reviewed = client.patch(
        path, json={"owner_id": owner.user_id, "state": review_state, "body": "Edited"}
    )
    assert_status(reviewed, 200)
    assert reviewed.json()["state"] == review_state
    assert reviewed.json()["body"] == "Edited"
    persisted = client.get(path, params=params)
    assert_status(persisted, 200)
    assert persisted.json() == reviewed.json()
    assert_status(client.post("/api/threads/today/send"), 404)


def test_draft_creation_is_owner_scoped(client: TestClient, dataset: Dataset) -> None:
    owner, other = dataset.team.users[:2]
    path = "/api/threads/today/draft"
    assert client.post(path, params={"owner_id": other.user_id}).status_code == 403
    assert (
        client.post(
            "/api/threads/missing/draft", params={"owner_id": owner.user_id}
        ).status_code
        == 404
    )


def test_pending_edits_persist_until_approval(
    client: TestClient, dataset: Dataset
) -> None:
    owner = dataset.team.users[0]
    path = "/api/threads/today/draft"
    review = {"owner_id": owner.user_id, "state": "pending", "body": "Edited"}
    assert client.patch(path, json=review).status_code == 404
    assert client.post(path, params={"owner_id": owner.user_id}).status_code == 200
    edited = client.patch(path, json=review)
    assert edited.status_code == 200
    assert edited.json()["body"] == "Edited"
    approved = client.patch(path, json={"owner_id": owner.user_id, "state": "approved"})
    assert approved.status_code == 200
    assert approved.json()["body"] == "Edited"
    assert approved.json()["subject"] == "Re: Earlier outreach"


def test_get_draft_validates_ids(client: TestClient, dataset: Dataset) -> None:
    owner = dataset.team.users[0]
    path = "/api/threads/today/draft"
    params = {"owner_id": owner.user_id}
    assert_status(client.get(path, params={"owner_id": "unknown"}), 404)
    assert_status(client.get("/api/threads/missing/draft", params=params), 404)
    assert_status(client.get(path), 422)


def test_draft_context_uses_original_subject_and_strips_quoted_history(
    dataset: Dataset,
) -> None:
    mailbox = dataset.mailbox.mailboxes[0]
    invite = next(
        msg for msg in mailbox.value if msg.subject.endswith("Kindra: intro call")
    )
    thread = ThreadAssessment(
        thread_id=invite.conversationId,
        owner_id=mailbox.user_id,
        contact_email="lmancini@kindra.co",
        status="meeting_booked",
        next_action=NextAction(
            action="update_crm_stage",
            due_date=dataset.team.lender.today,
            reason="Booked",
        ),
    )
    context = get_thread_context_source()(thread)

    assert context.subject == "Ashbrook Growth Capital <> Kindra"
    assert context.contact_name == "Luca Mancini"
    assert [message.sent_at for message in context.messages] == sorted(
        message.sent_at for message in context.messages
    )
    reply = next(
        message for message in context.messages if message.direction == "inbound"
    )
    assert reply.body.startswith("Yes, happy to chat.")
    assert "From:" not in reply.body
    assert "<p>" not in reply.body
