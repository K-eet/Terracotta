from collections.abc import Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from sqlite3 import connect
from threading import Barrier
from typing import cast

import pytest
from fastapi.testclient import TestClient
from httpx import Response

from api import main
from api.main import (
    DraftSource,
    app,
    get_assessment_source,
    get_draft_source,
    get_repository,
    get_thread_context_source,
)
from api.repository import SQLiteRepository
from terracotta.agent import assess
from terracotta.contracts import (
    Draft,
    DraftReview,
    Evidence,
    NextAction,
    Rules,
    SimulatedSend,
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


def test_colliding_graph_conversation_ids_keep_mailbox_contexts_separate(
    dataset: Dataset, monkeypatch: pytest.MonkeyPatch
) -> None:
    data = dataset.model_copy(deep=True)
    boxes = data.mailbox.mailboxes[:2]
    data.mailbox.mailboxes = boxes
    conversation_id = boxes[0].value[0].conversationId
    for box in boxes:
        box.value = box.value[:1]
        box.value[0].conversationId = conversation_id
    monkeypatch.setattr(main, "get_dataset", lambda: data)

    threads = assess(data, as_of=data.team.lender.today, rules=Rules())
    assert len(threads) == len(data.thread_ids) == 2
    assert {thread.thread_id for thread in threads} == data.thread_ids
    assert conversation_id not in data.thread_ids
    for thread in threads:
        assert [item.source_id for item in thread.evidence] == [
            box.value[0].id for box in boxes if box.user_id == thread.owner_id
        ]
        context = main._build_context(thread, as_of=data.team.lender.today)
        assert [message.message_id for message in context.messages] == [
            item.source_id for item in thread.evidence
        ]


def test_collision_preserves_saved_drafts_and_touches(
    dataset: Dataset, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data = dataset.model_copy(deep=True)
    first, second = data.mailbox.mailboxes[:2]
    for box in (first, second):
        sent = next(f.id for f in box.mailFolders if f.wellKnownName == "sentitems")
        box.value = [
            next(
                m
                for m in box.value
                if m.parentFolderId == sent and not m.meetingMessageType
            )
        ]
    raw_id = first.value[0].conversationId
    second.value[0].conversationId = raw_id
    data.mailbox.mailboxes = [first, second]
    db = tmp_path / "legacy.sqlite3"
    repository = SQLiteRepository(db)
    draft = Draft(
        thread_id=raw_id,
        owner_id=first.user_id,
        subject="Follow-up",
        body="Earlier draft",
    )
    repository.save_draft(draft)
    repository.save_review(
        raw_id,
        DraftReview(owner_id=first.user_id, state="approved"),
        first.value[0].sentDateTime + timedelta(minutes=1),
    )
    repository.save_draft(draft.model_copy(update={"body": "Pending draft"}))
    monkeypatch.setenv("TERRACOTTA_DB_PATH", str(db))
    monkeypatch.setattr(main, "get_dataset", lambda: data)
    main.cached_assessments.cache_clear()
    try:
        with TestClient(app) as client:
            threads = {t["owner_id"]: t for t in client.get("/api/threads").json()}
            original = threads[first.user_id]
            other = threads[second.user_id]
            assert any(e["excerpt"] == "Earlier draft" for e in original["evidence"])
            assert all(e["excerpt"] != "Earlier draft" for e in other["evidence"])
            path = f"/api/threads/{original['thread_id']}/draft"
            saved = client.get(path, params={"owner_id": first.user_id})
            assert_status(saved, 200)
            assert saved.json()["thread_id"] == original["thread_id"]
            assert saved.json()["body"] == "Pending draft"
            assert (
                client.get(
                    f"/api/threads/{other['thread_id']}/draft",
                    params={"owner_id": second.user_id},
                ).json()
                is None
            )
    finally:
        main.cached_assessments.cache_clear()


def test_unresolved_match_cannot_be_drafted_or_approved(
    client: TestClient, dataset: Dataset
) -> None:
    owner = dataset.team.users[0]
    path = "/api/threads/today/draft"
    assert_status(client.post(path, params={"owner_id": owner.user_id}), 200)
    assessments = app.dependency_overrides[get_assessment_source]

    def unresolved() -> main.AssessmentSource:
        def read(rules: Rules) -> list[ThreadAssessment]:
            threads: list[ThreadAssessment] = assessments()(rules)
            threads[0].next_action = NextAction(
                action="review_match",
                due_date=threads[0].next_action.due_date,
                reason="Confirm the contact.",
            )
            return threads

        return read

    app.dependency_overrides[get_assessment_source] = unresolved
    assert_status(client.post(path, params={"owner_id": owner.user_id}), 409)
    assert_status(
        client.patch(path, json={"owner_id": owner.user_id, "state": "approved"}), 409
    )


def test_api_uses_alternate_date_and_holiday_calendar(
    dataset: Dataset, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data = dataset.model_copy(deep=True)
    box = data.mailbox.mailboxes[0]
    sent_folder = next(f.id for f in box.mailFolders if f.wellKnownName == "sentitems")
    outbound = next(
        m
        for m in box.value
        if m.parentFolderId == sent_folder and m.meetingMessageType is None
    )
    outbound.body.content = "Would you like to discuss financing?"
    outbound.sentDateTime = datetime(2027, 2, 1, 12, tzinfo=UTC)
    future = outbound.model_copy(
        update={"id": "future", "sentDateTime": datetime(2027, 2, 12, 12, tzinfo=UTC)}
    )
    box.value = [outbound, future]
    data.mailbox.mailboxes = [box]
    data.team.lender.bank_holidays = (date(2027, 2, 2),)
    monkeypatch.setattr(main, "get_dataset", lambda: data)
    monkeypatch.setenv("TERRACOTTA_DB_PATH", str(tmp_path / "clock.sqlite3"))
    now = datetime(2027, 2, 11, 14, tzinfo=UTC)
    monkeypatch.setitem(app.dependency_overrides, main.get_wall_time, lambda: now)
    main.cached_assessments.cache_clear()
    try:
        with TestClient(app) as client:
            monkeypatch.setenv("TERRACOTTA_AS_OF", "2027-01-31")
            assert client.get("/api/demo").json()["thread_count"] == 0
            assert client.get("/api/threads").json() == []

            monkeypatch.setenv("TERRACOTTA_AS_OF", "2027-02-01")
            assert client.get("/api/demo").json()["as_of"] == "2027-02-01"
            assert client.get("/api/rules").json()["bank_holidays"] == ["2027-02-02"]
            (thread,) = client.get("/api/threads").json()
            assert thread["next_action"]["due_date"] == "2027-02-11"
            queue = f"/api/queue/{box.user_id}"
            assert client.get(queue).json() == []

            monkeypatch.setenv("TERRACOTTA_AS_OF", "2027-02-11")
            assert client.get(queue).json() == [thread]
            context = main._build_context(
                ThreadAssessment.model_validate(thread), as_of=now.date()
            )
            assert [message.message_id for message in context.messages] == [outbound.id]
            draft_path = f"/api/threads/{thread['thread_id']}/draft"
            assert_status(
                client.post(draft_path, params={"owner_id": box.user_id}), 200
            )
            approval = {"owner_id": box.user_id, "state": "approved"}
            monkeypatch.setenv("TERRACOTTA_AS_OF", "2027-02-01")
            blocked = client.patch(draft_path, json=approval)
            assert_status(blocked, 409)
            assert (
                blocked.json()["detail"]
                == "Draft was created after the current as-of date"
            )
            assert (
                client.get(draft_path, params={"owner_id": box.user_id}).json()["state"]
                == "pending"
            )
            assert (
                SQLiteRepository(tmp_path / "clock.sqlite3").list_simulated_sends()
                == ()
            )
            monkeypatch.setenv("TERRACOTTA_AS_OF", "2027-02-11")
            assert_status(
                client.patch(draft_path, json=approval),
                200,
            )
            (send,) = SQLiteRepository(
                tmp_path / "clock.sqlite3"
            ).list_simulated_sends()
            assert send.sent_at == now
    finally:
        main.cached_assessments.cache_clear()


def test_draft_context_excludes_simulated_sends_after_demo_date(
    client: TestClient, dataset: Dataset, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner_id = dataset.team.users[0].user_id
    monkeypatch.setenv("TERRACOTTA_AS_OF", "2027-02-01")
    repository = app.dependency_overrides[get_repository]()
    for day, body in [(1, "Visible send"), (2, "Future send")]:
        repository.save_draft(
            Draft(thread_id="today", owner_id=owner_id, subject="Outreach", body=body)
        )
        repository.save_review(
            "today",
            DraftReview(owner_id=owner_id, state="approved"),
            datetime(2027, 2, day, 12, tzinfo=UTC),
        )

    contexts: list[ThreadContext] = []
    draft_source: DraftSource = app.dependency_overrides[get_draft_source]()

    def capture(
        thread: ThreadAssessment, context: ThreadContext, owner: TeamMember
    ) -> Draft:
        contexts.append(context)
        return draft_source(thread, context, owner)

    monkeypatch.setitem(app.dependency_overrides, get_draft_source, lambda: capture)
    assert_status(
        client.post("/api/threads/today/draft", params={"owner_id": owner_id}), 200
    )
    (context,) = contexts
    assert [message.body for message in context.messages] == ["Visible send"]


def test_timing_updates_only_change_calendar_if_set(
    dataset: Dataset, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TERRACOTTA_DB_PATH", str(tmp_path / "rules.sqlite3"))
    default_holidays = [day.isoformat() for day in dataset.team.lender.bank_holidays]
    with TestClient(app) as client:
        updated = client.put("/api/rules", json={"follow_up_working_days": 5})
        assert_status(updated, 200)
        assert updated.json()["bank_holidays"] == default_holidays
        custom = ["2027-02-02"]
        assert_status(client.put("/api/rules", json={"bank_holidays": custom}), 200)
        updated = client.put("/api/rules", json={"follow_up_working_days": 6})
        assert updated.json()["bank_holidays"] == custom
        assert client.get("/api/rules").json()["bank_holidays"] == custom
        cleared = client.put("/api/rules", json={"bank_holidays": []})
        assert cleared.json()["bank_holidays"] == []


def test_calendar_update_keeps_previously_saved_intervals(client: TestClient) -> None:
    path = "/api/rules"
    saved = client.put(
        path, json={"follow_up_working_days": 11, "reply_working_days": 5}
    )
    assert_status(saved, 200)

    holidays = ["2026-12-21"]
    calendar = client.put(path, json={"bank_holidays": holidays})
    assert_status(calendar, 200)
    expected = {**saved.json(), "bank_holidays": holidays}
    assert calendar.json() == expected
    assert client.put(path, json={}).json() == expected
    assert client.get(path).json() == expected


@pytest.mark.parametrize(
    "payload",
    [
        {"reply_working_days": True},
        {"reply_working_days": "5"},
        {"reply_working_day": 5},
        {"bank_holidays": [0]},
        {"bank_holidays": ["2026-12-21T00:00:00"]},
    ],
)
def test_invalid_rule_updates_leave_saved_rules_unchanged(
    client: TestClient, payload: dict[str, object]
) -> None:
    path = "/api/rules"
    saved = client.get(path).json()

    assert_status(client.put(path, json=payload), 422)
    assert client.get(path).json() == saved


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


def test_concurrent_rule_updates_preserve_disjoint_fields(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repository = SQLiteRepository(tmp_path / "rules.sqlite3")
    read = repository.get_rules
    read_barrier = Barrier(2)
    start_barrier = Barrier(2)

    def synchronize_separate_reads() -> Rules:
        rules = read()
        read_barrier.wait(timeout=5)
        return rules

    monkeypatch.setattr(repository, "get_rules", synchronize_separate_reads)
    monkeypatch.setitem(app.dependency_overrides, get_repository, lambda: repository)
    with TestClient(app) as client, ThreadPoolExecutor(max_workers=2) as workers:

        def put(update: dict[str, object]) -> Response:
            start_barrier.wait(timeout=5)
            return cast(Response, client.put("/api/rules", json=update))

        interval = workers.submit(put, {"reply_working_days": 5})
        calendar = workers.submit(put, {"bank_holidays": ["2026-12-21"]})
        assert_status(interval.result(), 200)
        assert_status(calendar.result(), 200)
    rules = read()
    assert rules.reply_working_days == 5
    assert rules.bank_holidays == (date(2026, 12, 21),)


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


def test_thread_and_draft_accept_an_opaque_id(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    thread_id = "tenant:outlook:mailbox/AA+%2F=/draft"
    row = client.get("/api/threads/today").json()
    thread = ThreadAssessment.model_validate({**row, "thread_id": thread_id})
    monkeypatch.setitem(
        app.dependency_overrides, get_assessment_source, lambda: lambda _: [thread]
    )
    key = {"thread_id": thread_id}
    detail = client.get("/api/thread", params=key)
    assert_status(detail, 200)
    assert detail.json()["thread_id"] == thread_id

    path = "/api/thread/draft"
    owner = {"owner_id": thread.owner_id}
    generated = client.post(path, params={**key, **owner})
    assert_status(generated, 200)
    assert generated.json()["thread_id"] == thread_id
    assert client.get(path, params={**key, **owner}).json() == generated.json()
    edited = client.patch(
        path, params=key, json={**owner, "state": "pending", "body": "Edited"}
    )
    assert_status(edited, 200)
    assert edited.json()["body"] == "Edited"
    assert_status(client.get("/api/thread", params={"thread_id": "unknown"}), 404)


def test_approved_drafts_allow_only_identical_approval_retries(
    client: TestClient, dataset: Dataset, tmp_path: Path
) -> None:
    params = {"owner_id": dataset.team.users[0].user_id}
    path = "/api/threads/today/draft"
    assert_status(client.post(path, params=params), 200)
    approval = {**params, "state": "approved", "body": "Sent body"}
    approved = client.patch(path, json=approval)
    assert_status(approved, 200)
    repo = SQLiteRepository(tmp_path / "test.sqlite3")
    (sent,) = repo.list_simulated_sends()
    assert sent.body == "Sent body"

    for retry in (approval, {**params, "state": "approved"}):
        response = client.patch(path, json=retry)
        assert_status(response, 200)
        assert response.json() == approved.json()

    for edit in (
        {**approval, "body": "Not sent"},
        {**params, "state": "pending"},
        {**params, "state": "dismissed"},
    ):
        response = client.patch(path, json=edit)
        assert_status(response, 409)
        assert response.json() == {"detail": "Draft already sent"}

    assert client.get(path, params=params).json() == approved.json()
    assert repo.list_simulated_sends() == (sent,)


def test_identical_approval_retry_after_reaching_the_touch_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db = tmp_path / "retry.sqlite3"
    monkeypatch.setenv("TERRACOTTA_DB_PATH", str(db))
    with TestClient(app) as client:
        rules = Rules(max_unanswered_touches=1)
        assert_status(client.put("/api/rules", json=rules.model_dump(mode="json")), 200)
        thread = client.get("/api/threads", params={"status": "live"}).json()[0]
        thread_path = f"/api/threads/{thread['thread_id']}"
        path = f"{thread_path}/draft"
        params = {"owner_id": thread["owner_id"]}
        approval = {**params, "state": "approved", "body": "An approved reply."}
        assert_status(client.post(path, params=params), 200)
        approved = client.patch(path, json=approval)
        assert_status(approved, 200)
        (sent,) = SQLiteRepository(db).list_simulated_sends()
        assert client.get(thread_path).json()["next_action"]["action"] == (
            "close_or_try_other_contact"
        )

        retry = client.patch(path, json=approval)
        assert_status(retry, 200)
        assert retry.json() == approved.json()
        assert SQLiteRepository(db).list_simulated_sends() == (sent,)


@pytest.mark.parametrize("status", ["live", "meeting_booked", "declined"])
def test_simulated_approval_with_real_assessor(
    status: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TERRACOTTA_DB_PATH", str(tmp_path / "demo.sqlite3"))
    with TestClient(app) as client:
        threads = client.get("/api/threads", params={"status": status})
        assert_status(threads, 200)
        baseline = next(
            thread
            for thread in threads.json()
            if status != "live" or thread["next_action"]["due_date"] <= "2026-12-13"
        )
        path = f"/api/threads/{baseline['thread_id']}"
        params = {"owner_id": baseline["owner_id"]}
        queue = f"/api/queue/{baseline['owner_id']}"
        if status == "live":
            assert baseline["thread_id"] in {
                thread["thread_id"] for thread in client.get(queue).json()
            }
        assert_status(client.post(f"{path}/draft", params=params), 200)
        reviewed = client.patch(
            f"{path}/draft",
            json={**params, "state": "approved", "body": "Approved offline follow-up."},
        )
        assert_status(reviewed, 200)
        assert reviewed.json()["state"] == "approved"
        response = client.get(path)
        assert_status(response, 200)
        updated = response.json()
        if status == "declined":
            assert updated["evidence"] == baseline["evidence"]
        else:
            assert updated["evidence"][-1]["source_id"].startswith("simulated:")
        if status == "live":
            assert updated["status"] == "awaiting_reply"
            assert updated["next_action"]["action"] == "follow_up"
            assert updated["next_action"]["due_date"] == "2026-12-22"
            assert baseline["thread_id"] not in {
                thread["thread_id"] for thread in client.get(queue).json()
            }
            rules = Rules.model_validate(client.get("/api/rules").json()).model_copy(
                update={"follow_up_working_days": 10}
            )
            assert_status(
                client.put("/api/rules", json=rules.model_dump(mode="json")), 200
            )
            assert client.get(path).json()["next_action"]["due_date"] == "2026-12-29"
        else:
            assert updated["status"] == baseline["status"]
            assert updated["next_action"] == baseline["next_action"]


def save_legacy_draft(db: Path, draft: Draft) -> None:
    with closing(connect(db)) as connection, connection:
        connection.execute(
            "UPDATE drafts SET payload = ? WHERE thread_id = ? AND owner_id = ?",
            (
                draft.model_dump_json(exclude={"kind", "to_email"}),
                draft.thread_id,
                draft.owner_id,
            ),
        )


@pytest.mark.parametrize(
    "action",
    ["park_until", "fix_address", "close_and_suppress", "close_or_try_other_contact"],
)
def test_approval_without_email_keeps_thread_and_does_not_record_send(
    action: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db = tmp_path / "approval.sqlite3"
    monkeypatch.setenv("TERRACOTTA_DB_PATH", str(db))
    with TestClient(app) as client:
        baseline = next(
            t
            for t in client.get("/api/threads").json()
            if t["next_action"]["action"] == action
        )
        path = f"/api/threads/{baseline['thread_id']}"
        params = {"owner_id": baseline["owner_id"]}
        assert_status(client.post(f"{path}/draft", params=params), 200)
        approval = client.patch(f"{path}/draft", json={**params, "state": "approved"})
        assert_status(approval, 200)
        assert approval.json()["state"] == "approved"
        assert client.get(path).json() == baseline
        assert SQLiteRepository(db).list_simulated_sends() == ()


def test_legacy_parked_draft_requires_regeneration_before_approval(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db = tmp_path / "parked.sqlite3"
    monkeypatch.setenv("TERRACOTTA_DB_PATH", str(db))
    with TestClient(app) as client:
        thread = next(
            t
            for t in client.get("/api/threads", params={"status": "not_now"}).json()
            if t["next_action"]["action"] == "park_until"
        )
        path = f"/api/threads/{thread['thread_id']}/draft"
        params = {"owner_id": thread["owner_id"]}
        pending = client.post(path, params=params)
        assert_status(pending, 200)
        save_legacy_draft(db, Draft.model_validate(pending.json()))
        review = {**params, "state": "approved"}
        assert_status(client.patch(path, json=review), 422)
        assert SQLiteRepository(db).list_simulated_sends() == ()
        assert_status(client.post(path, params=params), 200)
        approval = client.patch(path, json=review)
        assert_status(approval, 200)
        assert approval.json()["kind"] == "note"
        assert SQLiteRepository(db).list_simulated_sends() == ()


@pytest.mark.parametrize("old_limit,new_limit", [(1, 100), (100, 1)])
def test_approval_rejects_drafts_stale_after_rule_changes(
    old_limit: int, new_limit: int, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db = tmp_path / "stale.sqlite3"
    monkeypatch.setenv("TERRACOTTA_DB_PATH", str(db))
    with TestClient(app) as client:
        thread = client.get("/api/threads", params={"status": "awaiting_reply"}).json()[
            0
        ]
        path = f"/api/threads/{thread['thread_id']}/draft"
        params = {"owner_id": thread["owner_id"]}
        review = {**params, "state": "approved"}
        repo = SQLiteRepository(db)

        def set_touch_limit(limit: int) -> None:
            rules = Rules(max_unanswered_touches=limit)
            assert_status(
                client.put("/api/rules", json=rules.model_dump(mode="json")), 200
            )

        set_touch_limit(old_limit)
        assert_status(client.post(path, params=params), 200)
        set_touch_limit(new_limit)
        before = repo.get_draft(thread["thread_id"], params["owner_id"])
        response = client.patch(path, json=review)
        assert_status(response, 422)
        assert response.json() == {
            "detail": "Draft no longer matches current thread action; regenerate before approving"
        }
        assert repo.get_draft(thread["thread_id"], params["owner_id"]) == before
        assert repo.list_simulated_sends() == ()
        assert_status(client.post(path, params=params), 200)
        assert_status(client.patch(path, json=review), 200)
        assert len(repo.list_simulated_sends()) == (1 if new_limit > old_limit else 0)


@pytest.mark.parametrize("body", ["", " \n\t", None])
def test_review_rejects_blank_draft_body(
    body: str | None, client: TestClient, dataset: Dataset, tmp_path: Path
) -> None:
    owner_id = dataset.team.users[0].user_id
    repo = SQLiteRepository(tmp_path / "test.sqlite3")
    pending = Draft(thread_id="today", owner_id=owner_id, subject="Intro", body="Hello")
    review: dict[str, str] = {"owner_id": owner_id, "state": "approved"}
    if body is not None:
        review["body"] = body
    else:
        pending.body = " "
    repo.save_draft(pending)
    assert_status(client.patch("/api/threads/today/draft", json=review), 422)
    assert repo.get_draft("today", owner_id) == pending
    assert repo.list_simulated_sends() == ()


@pytest.mark.parametrize("body", ["", " \n\t"])
def test_saving_draft_edits_rejects_blank_body(
    body: str, client: TestClient, dataset: Dataset
) -> None:
    owner = {"owner_id": dataset.team.users[0].user_id}
    path = "/api/threads/today/draft"
    draft = client.post(path, params=owner)
    assert_status(draft, 200)

    response = client.patch(path, json={**owner, "state": "pending", "body": body})
    assert_status(response, 422)
    assert response.json()["detail"][0]["loc"] == ["body", "body"]
    assert client.get(path, params=owner).json() == draft.json()


@pytest.mark.parametrize("saved_draft", ["fresh", "legacy", "stale_recipient"])
def test_referral_approval_starts_new_thread(
    saved_draft: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db = tmp_path / "referral.sqlite3"
    monkeypatch.setenv("TERRACOTTA_DB_PATH", str(db))
    with TestClient(app) as client:
        baseline = next(
            t
            for t in client.get("/api/threads", params={"status": "referred"}).json()
            if t["extracted"]["referred_contact"]["email"]
        )
        recipient = baseline["extracted"]["referred_contact"]["email"]
        thread_id = baseline["thread_id"]
        path = f"/api/threads/{thread_id}"
        params = {"owner_id": baseline["owner_id"]}
        response = client.post(f"{path}/draft", params=params)
        assert_status(response, 200)
        drafted = response.json()
        if saved_draft == "legacy":
            save_legacy_draft(
                db, Draft.model_validate({**drafted, "subject": "Re: Prior outreach"})
            )
        elif saved_draft == "stale_recipient":
            SQLiteRepository(db).save_draft(
                Draft.model_validate({**drafted, "to_email": baseline["contact_email"]})
            )
        if saved_draft != "fresh":
            assert_status(
                client.patch(f"{path}/draft", json={**params, "state": "approved"}), 422
            )
            assert SQLiteRepository(db).list_simulated_sends() == ()
            assert_status(client.post(f"{path}/draft", params=params), 200)
        review = client.patch(f"{path}/draft", json={**params, "state": "approved"})
        assert_status(review, 200)
        assert client.get(path).json() == baseline
        assert drafted["to_email"] == recipient != baseline["contact_email"]
        assert not drafted["subject"].lower().startswith("re:")
        assert review.json()["subject"] == drafted["subject"]
        assert review.json()["to_email"] == recipient
        intro_id = f"intro:{thread_id}"
        intro = client.get(f"/api/threads/{intro_id}")
        assert_status(intro, 200)
        assert intro.json()["status"] == "awaiting_reply"
        assert intro.json()["contact_email"] == recipient
        assert intro.json()["owner_id"] == baseline["owner_id"]
        assert intro.json()["company_id"] == baseline["company_id"]
        assert intro.json()["evidence"][0]["excerpt"] == drafted["body"][:500]
        (send,) = SQLiteRepository(db).list_simulated_sends()
        assert send.model_dump()["kind"] == "new_intro"
        assert send.model_dump()["to_email"] == recipient
        assert_status(client.post(f"{path}/draft", params=params), 200)
        edited = client.patch(
            f"{path}/draft",
            json={**params, "state": "approved", "body": "Retry with edited copy"},
        )
        assert_status(edited, 409)
        assert edited.json() == {"detail": "Draft already sent"}
        pending = client.get(f"{path}/draft", params=params).json()
        assert pending["state"] == "pending"
        assert pending["body"] == send.body

        retry = client.patch(f"{path}/draft", json={**params, "state": "approved"})
        assert_status(retry, 200)
        assert retry.json() == review.json()
        assert client.get(f"{path}/draft", params=params).json() == retry.json()
        assert SQLiteRepository(db).list_simulated_sends() == (send,)
        assert (
            client.get(f"/api/threads/{intro_id}").json()["evidence"][0]["excerpt"]
            == retry.json()["body"][:500]
        )
        assert_status(client.post(f"/api/threads/{intro_id}/draft", params=params), 200)


def test_regenerated_referral_can_retry_approval_after_recipient_case_changes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repository = SQLiteRepository(tmp_path / "referral-case.sqlite3")
    monkeypatch.setenv("TERRACOTTA_DB_PATH", str(repository.path))
    with TestClient(app) as client:
        referral = next(
            ThreadAssessment.model_validate(t)
            for t in client.get("/api/threads", params={"status": "referred"}).json()
            if t["extracted"]["referred_contact"]["email"]
        )
        path = f"/api/threads/{referral.thread_id}/draft"
        owner = {"owner_id": referral.owner_id}
        approval = {**owner, "state": "approved"}

        assert_status(client.post(path, params=owner), 200)
        assert_status(client.patch(path, json=approval), 200)
        (send,) = repository.list_simulated_sends()

        contact = referral.extracted.referred_contact
        assert contact is not None and contact.email is not None
        updated_email = contact.email.swapcase()
        contact.email = updated_email
        monkeypatch.setitem(
            app.dependency_overrides,
            get_assessment_source,
            lambda: lambda _: [referral],
        )
        regenerated = client.post(path, params=owner)
        assert_status(regenerated, 200)
        assert regenerated.json()["to_email"] == updated_email != send.to_email

        approved = client.patch(path, json=approval)
        assert_status(approved, 200)
        retried = client.patch(path, json=approval)
        assert_status(retried, 200)
        assert retried.json() == approved.json()
        assert retried.json()["to_email"] == updated_email
        assert repository.list_simulated_sends() == (send,)
        monkeypatch.delitem(app.dependency_overrides, get_assessment_source)
        intro = client.get(f"/api/threads/intro:{referral.thread_id}")
        assert_status(intro, 200)
        assert intro.json()["contact_email"] == send.to_email


def test_referral_can_be_approved_before_a_later_send_when_rewinding(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repository = SQLiteRepository(tmp_path / "referral-rewind.sqlite3")
    monkeypatch.setenv("TERRACOTTA_DB_PATH", str(repository.path))
    with TestClient(app) as client:
        referral = next(
            t
            for t in client.get("/api/threads", params={"status": "referred"}).json()
            if t["extracted"]["referred_contact"]["email"]
        )
        thread_id = referral["thread_id"]
        draft_path = f"/api/threads/{thread_id}/draft"
        intro_path = f"/api/threads/intro:{thread_id}"
        owner = {"owner_id": referral["owner_id"]}

        def approve_intro() -> None:
            assert_status(client.post(draft_path, params=owner), 200)
            response = client.patch(draft_path, json={**owner, "state": "approved"})
            assert_status(response, 200)
            assert response.json()["state"] == "approved"

        monkeypatch.setenv("TERRACOTTA_AS_OF", "2027-02-02")
        approve_intro()
        assert_status(client.get(intro_path), 200)

        monkeypatch.setenv("TERRACOTTA_AS_OF", "2027-02-01")
        assert_status(client.get(intro_path), 404)
        approve_intro()
        assert_status(client.get(intro_path), 200)
        approve_intro()
        monkeypatch.setenv("TERRACOTTA_AS_OF", "2027-02-02")
        intro = client.get(intro_path)
        assert_status(intro, 200)
        assert len(intro.json()["evidence"]) == 1
        (send,) = repository.list_simulated_sends()
        assert send.sent_at.date() == date(2027, 2, 1)


@pytest.mark.parametrize("use_query", [False, True], ids=["path", "query"])
def test_colliding_referral_uses_owner_scoped_storage_for_intro_and_follow_up(
    dataset: Dataset, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, use_query: bool
) -> None:
    data = dataset.model_copy(deep=True)
    referral = next(
        thread
        for thread in assess(data, as_of=data.team.lender.today, rules=Rules())
        if thread.next_action.action == "add_contact_and_start_thread"
        and thread.extracted.referred_contact
        and thread.extracted.referred_contact.email
    )
    raw_id = referral.thread_id
    owner = next(
        box for box in data.mailbox.mailboxes if box.user_id == referral.owner_id
    )
    other = next(box for box in data.mailbox.mailboxes if box.user_id != owner.user_id)
    owner.value = [
        message for message in owner.value if message.conversationId == raw_id
    ]
    other.value = [
        next(message for message in other.value if not message.meetingMessageType)
    ]
    other.value[0].conversationId = raw_id
    data.mailbox.mailboxes = [owner, other]
    ids = data.thread_ids_by_mailbox()
    public_id = ids[owner.user_id, raw_id]
    assert public_id != raw_id
    intro_id = f"intro:{public_id}"
    db = tmp_path / "colliding-referral.sqlite3"
    repository = SQLiteRepository(db)
    monkeypatch.setenv("TERRACOTTA_DB_PATH", str(db))
    monkeypatch.setattr(main, "get_dataset", lambda: data)
    main.cached_assessments.cache_clear()
    params = {"owner_id": owner.user_id}
    approval = {**params, "state": "approved"}
    try:
        with TestClient(app) as client:

            def request(
                method: str,
                thread_id: str,
                resource: str = "",
                *,
                include_owner: bool = False,
                body: dict[str, str] | None = None,
            ) -> Response:
                path = (
                    f"/api/thread{resource}"
                    if use_query
                    else f"/api/threads/{thread_id}{resource}"
                )
                query = {"thread_id": thread_id} if use_query else {}
                if include_owner:
                    query.update(params)
                response: Response = client.request(
                    method, path, params=query, json=body
                )
                return response

            response = request("POST", public_id, "/draft", include_owner=True)
            assert_status(response, 200)
            draft = Draft.model_validate(response.json())
            assert draft.kind == "new_intro"
            repository.save_draft(
                draft.model_copy(
                    update={"thread_id": raw_id, "to_email": "wrong@example.com"}
                )
            )
            assert_status(request("PATCH", public_id, "/draft", body=approval), 422)
            assert repository.list_simulated_sends() == ()
            assert_status(request("POST", public_id, "/draft", include_owner=True), 200)
            approved = request("PATCH", public_id, "/draft", body=approval)
            assert_status(approved, 200)
            assert approved.json()["thread_id"] == public_id

            intro = request("GET", intro_id)
            assert_status(intro, 200)
            assert intro.json()["contact_email"] == draft.to_email
            assert_status(request("GET", f"intro:{ids[other.user_id, raw_id]}"), 404)
            follow_up = request("POST", intro_id, "/draft", include_owner=True)
            assert_status(follow_up, 200)
            assert follow_up.json()["kind"] == "reply"
            assert follow_up.json()["to_email"] == draft.to_email
            assert follow_up.json()["subject"] == f"Re: {draft.subject}"
            assert (
                request("GET", intro_id, "/draft", include_owner=True).json()
                == follow_up.json()
            )
            approved = request("PATCH", intro_id, "/draft", body=approval)
            assert_status(approved, 200)
            assert approved.json()["thread_id"] == intro_id
            assert [
                (send.owner_id, send.thread_id, send.kind)
                for send in repository.list_simulated_sends()
            ] == [
                (owner.user_id, raw_id, "new_intro"),
                (owner.user_id, f"intro:{raw_id}", "reply"),
            ]
            updated = request("GET", intro_id)
            assert_status(updated, 200)
            assert follow_up.json()["body"][:500] in {
                item["excerpt"] for item in updated.json()["evidence"]
            }
    finally:
        main.cached_assessments.cache_clear()


def test_referral_approval_requires_a_recipient(
    client: TestClient,
    dataset: Dataset,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    owner_id = dataset.team.users[0].user_id
    referral = ThreadAssessment(
        thread_id="today",
        owner_id=owner_id,
        status="referred",
        next_action=NextAction(
            action="add_contact_and_start_thread",
            due_date=dataset.team.lender.today,
            reason="Referral without email",
        ),
    )
    monkeypatch.setitem(
        app.dependency_overrides, get_assessment_source, lambda: lambda _: [referral]
    )
    repo = SQLiteRepository(tmp_path / "test.sqlite3")
    pending = Draft(
        thread_id="today",
        owner_id=owner_id,
        subject="Introduction",
        body="Hello",
        kind="new_intro",
    )
    repo.save_draft(pending)
    response = client.patch(
        "/api/threads/today/draft", json={"owner_id": owner_id, "state": "approved"}
    )
    assert_status(response, 422)
    assert repo.get_draft("today", owner_id) == pending
    assert repo.list_simulated_sends() == ()


def test_approval_simulates_send_and_reassesses_with_current_rules(
    client: TestClient,
    dataset: Dataset,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    owner, other = dataset.team.users[:2]
    today = dataset.team.lender.today
    path = "/api/threads/today"
    draft_path = f"{path}/draft"
    queue = f"/api/queue/{owner.user_id}"
    assessment = ThreadAssessment(
        thread_id="today",
        owner_id=owner.user_id,
        company_name="Acme",
        company_domain="acme.test",
        status="live",
        next_action=NextAction(action="reply", due_date=today, reason="Replied"),
    )

    def fake_assess(
        data: Dataset,
        *,
        as_of: date,
        rules: Rules,
        simulated_sends: Sequence[SimulatedSend] = (),
    ) -> list[ThreadAssessment]:
        assert data.team.lender.today == today
        assert as_of == today
        updated = assessment
        if simulated_sends:
            (send,) = simulated_sends
            assert (send.thread_id, send.owner_id) == ("today", owner.user_id)
            assert send.body == "Approved copy"
            due_dates = {7: date(2026, 12, 22), 10: date(2026, 12, 29)}
            updated = assessment.model_copy(
                update={
                    "status": "awaiting_reply",
                    "next_action": NextAction(
                        action="follow_up",
                        due_date=due_dates[rules.follow_up_working_days],
                        reason="Simulated outbound",
                    ),
                }
            )
        return [
            updated,
            assessment.model_copy(
                update={
                    "thread_id": "other",
                    "owner_id": other.user_id,
                }
            ),
        ]

    assessment_override = app.dependency_overrides.pop(get_assessment_source)
    monkeypatch.setattr(main, "assess", fake_assess)
    main.cached_assessments.cache_clear()
    try:
        params = {"owner_id": owner.user_id}
        assert client.get(queue).json()[0]["thread_id"] == "today"
        assert client.get(path).json()["status"] == "live"
        conflicts = client.get("/api/conflicts").json()
        assert conflicts[0]["company_domain"] == "acme.test"
        assert_status(client.post(draft_path, params=params), 200)
        assert_status(
            client.patch(draft_path, json={**params, "state": "dismissed"}), 200
        )
        assert client.get(path).json()["status"] == "live"
        assert_status(
            client.patch(draft_path, json={**params, "state": "approved"}), 409
        )
        assert client.get(draft_path, params=params).json()["state"] == "dismissed"
        assert_status(client.post(draft_path, params=params), 200)
        approved = client.patch(
            draft_path,
            json={**params, "state": "approved", "body": "Approved copy"},
        )
        assert_status(approved, 200)
        assert approved.json()["state"] == "approved"
        assert approved.json()["body"] == "Approved copy"
        assert_status(
            client.patch(draft_path, json={**params, "state": "approved"}), 200
        )
        thread = client.get(path).json()
        assert thread["status"] == "awaiting_reply"
        assert thread["next_action"]["action"] == "follow_up"
        assert thread["next_action"]["due_date"] == "2026-12-22"
        assert client.get(queue).json() == []
        assert client.get(
            "/api/threads", params={**params, "status": "awaiting_reply"}
        ).json() == [thread]
        assert client.get("/api/conflicts").json() == conflicts

        repo = SQLiteRepository(tmp_path / "test.sqlite3")
        (send,) = repo.list_simulated_sends()
        assert (send.thread_id, send.owner_id) == ("today", owner.user_id)
        assert send.subject == "Re: Earlier outreach"
        assert send.body == "Approved copy"
        assert send.sent_at.date() == today
        assert send.sent_at.utcoffset() == timedelta()

        app.dependency_overrides[get_repository] = lambda: SQLiteRepository(
            tmp_path / "test.sqlite3"
        )
        main.cached_assessments.cache_clear()
        assert client.get(path).json() == thread
        rules = Rules(follow_up_working_days=10)
        assert_status(client.put("/api/rules", json=rules.model_dump(mode="json")), 200)
        assert client.get(path).json()["next_action"]["due_date"] == "2026-12-29"

        contexts: list[ThreadContext] = []
        draft_source: DraftSource = app.dependency_overrides[get_draft_source]()

        def record_context(
            thread: ThreadAssessment, context: ThreadContext, user: TeamMember
        ) -> Draft:
            contexts.append(context)
            return draft_source(thread, context, user)

        app.dependency_overrides[get_draft_source] = lambda: record_context
        assert_status(client.post(draft_path, params=params), 200)
        (message,) = contexts[0].messages
        assert message.direction == "outbound"
        assert message.body == "Approved copy"
        assert message.sent_at.date() == today
    finally:
        main.cached_assessments.cache_clear()
        app.dependency_overrides[get_assessment_source] = assessment_override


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
    context = get_thread_context_source(dataset.team.lender.today)(thread)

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


def test_draft_context_omits_html_blockquotes_but_keeps_line_breaks(
    dataset: Dataset, monkeypatch: pytest.MonkeyPatch
) -> None:
    data = dataset.model_copy(deep=True)
    mailbox = data.mailbox.mailboxes[0]
    message = mailbox.value[0]
    mailbox.value = [message]
    message.body.contentType = "html"
    message.body.content = (
        "<p>New reply.<br>Can we meet?</p><blockquote>Old decline.</blockquote>"
    )
    monkeypatch.setattr(main, "get_dataset", lambda: data)
    as_of = message.sentDateTime.date()
    thread = ThreadAssessment(
        thread_id=data.thread_ids_by_mailbox()[mailbox.user_id, message.conversationId],
        owner_id=mailbox.user_id,
        status="live",
        next_action=NextAction(action="follow_up", due_date=as_of, reason="Reply"),
    )

    context = get_thread_context_source(as_of)(thread)

    assert [item.body for item in context.messages] == ["New reply.\nCan we meet?"]
