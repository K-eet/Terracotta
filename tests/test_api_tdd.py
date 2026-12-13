from collections.abc import Iterator
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from api.main import app, get_assessment_source, get_draft_source, get_repository
from api.repository import SQLiteRepository
from terracotta.contracts import Draft, Evidence, NextAction, Rules, ThreadAssessment
from terracotta.dataset import Dataset, TeamMember

pytestmark = pytest.mark.xfail(
    strict=True, reason="TDD: backend API", raises=AssertionError
)


@pytest.fixture
def client(tmp_path: Path, dataset: Dataset) -> Iterator[TestClient]:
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

    def draft_source(thread: ThreadAssessment, user: TeamMember) -> Draft:
        return Draft(
            thread_id=thread.thread_id,
            owner_id=user.user_id,
            subject="Follow-up",
            body="Hello",
        )

    app.dependency_overrides[get_repository] = lambda: repository
    app.dependency_overrides[get_assessment_source] = lambda: lambda rules: threads
    app.dependency_overrides[get_draft_source] = lambda: draft_source
    try:
        with TestClient(app) as test_client:
            yield test_client
    finally:
        del app.dependency_overrides[get_repository]
        del app.dependency_overrides[get_assessment_source]
        del app.dependency_overrides[get_draft_source]


def test_owner_queue_due_today_or_earlier_sorted_overdue_first(
    client: TestClient, dataset: Dataset
) -> None:
    response = client.get(f"/api/queue/{dataset.team.users[0].user_id}")
    assert response.status_code == 200
    assert [row["thread_id"] for row in response.json()] == ["oldest", "newer", "today"]


def test_pipeline_supports_owner_and_status_filters(
    client: TestClient, dataset: Dataset
) -> None:
    owner = dataset.team.users[1]
    response = client.get(
        "/api/threads", params={"owner_id": owner.user_id, "status": "awaiting_reply"}
    )
    assert response.status_code == 200
    assert [row["thread_id"] for row in response.json()] == ["other"]
    assert client.get("/api/threads", params={"status": "declined"}).json() == []


def test_conflicts_group_duplicate_company_records_by_domain(
    client: TestClient, dataset: Dataset
) -> None:
    response = client.get("/api/conflicts")
    assert response.status_code == 200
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
    assert response.status_code == 200
    assert response.json()["evidence"][0]["source_id"] == "message-1"
    assert client.get("/api/threads/missing").status_code == 404


def test_owner_list_comes_from_team_export(
    client: TestClient, dataset: Dataset
) -> None:
    response = client.get("/api/owners")
    assert response.status_code == 200
    assert {row["user_id"] for row in response.json()} == {
        user.user_id for user in dataset.team.users
    }


def test_rules_are_editable_and_persisted(client: TestClient) -> None:
    assert client.get("/api/rules").status_code == 200
    rules = Rules(follow_up_working_days=5).model_dump(mode="json")
    response = client.put("/api/rules", json=rules)
    assert response.status_code == 200
    assert client.get("/api/rules").json() == rules


@pytest.mark.parametrize("review_state", ["approved", "dismissed"])
def test_only_owner_can_review_without_sending(
    client: TestClient, dataset: Dataset, review_state: str
) -> None:
    owner, other = dataset.team.users[:2]
    path = "/api/threads/today/draft"
    draft = client.post(path, params={"owner_id": owner.user_id})
    assert draft.status_code == 200
    assert draft.json()["state"] == "pending"
    forbidden = client.patch(
        path, json={"owner_id": other.user_id, "state": review_state}
    )
    assert forbidden.status_code == 403
    reviewed = client.patch(
        path, json={"owner_id": owner.user_id, "state": review_state, "body": "Edited"}
    )
    assert reviewed.status_code == 200
    assert reviewed.json()["state"] == review_state
    assert reviewed.json()["body"] == "Edited"
    assert client.post("/api/threads/today/send").status_code == 404
