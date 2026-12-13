from datetime import UTC, datetime
from pathlib import Path

from api.repository import SQLiteRepository
from api.simulated import SimulatedSend
from terracotta.contracts import Draft, DraftReview, Rules


def test_sqlite_keeps_rules_and_owner_scoped_drafts(tmp_path: Path) -> None:
    path = tmp_path / "terracotta.sqlite3"
    repo = SQLiteRepository(path)
    assert repo.get_rules() == Rules()
    rules = Rules(reply_working_days=3)
    draft = Draft(thread_id="thread", owner_id="owner", subject="Hello", body="Draft")
    repo.save_rules(rules)
    repo.save_draft(draft)
    reopened = SQLiteRepository(path)
    assert reopened.get_rules() == rules
    assert reopened.get_draft("thread", "owner") == draft
    assert reopened.get_draft("thread", "other") is None


def test_sqlite_keeps_one_simulated_send_per_generated_draft(tmp_path: Path) -> None:
    path = tmp_path / "terracotta.sqlite3"
    repo = SQLiteRepository(path)
    pending = Draft(thread_id="thread", owner_id="owner", subject="Hello", body="Draft")
    approved = pending.model_copy(update={"state": "approved"})
    send = SimulatedSend(
        thread_id=pending.thread_id,
        owner_id=pending.owner_id,
        subject=pending.subject,
        body=pending.body,
        sent_at=datetime(2026, 12, 13, tzinfo=UTC),
    )
    repo.save_draft(pending)
    review = DraftReview(owner_id=pending.owner_id, state="approved")
    assert repo.save_review(pending.thread_id, review, send.sent_at) == approved
    assert repo.save_review(pending.thread_id, review, send.sent_at) == approved
    assert repo.list_simulated_sends() == (send,)

    repo.save_draft(pending)
    another_send = send.model_copy(update={"body": "Second follow-up"})
    second_review = review.model_copy(update={"body": another_send.body})
    repo.save_review(pending.thread_id, second_review, another_send.sent_at)
    reopened = SQLiteRepository(path)
    assert reopened.get_draft("thread", "owner") == approved.model_copy(
        update={"body": another_send.body}
    )
    assert reopened.list_simulated_sends() == (send, another_send)


def test_reapproval_records_a_missing_simulated_send_for_legacy_draft(
    tmp_path: Path,
) -> None:
    repo = SQLiteRepository(tmp_path / "terracotta.sqlite3")
    draft = Draft(
        thread_id="thread",
        owner_id="owner",
        subject="Hello",
        body="Body",
        state="approved",
    )
    repo.save_draft(draft)
    assert repo.list_simulated_sends() == ()
    review = DraftReview(owner_id=draft.owner_id, state="approved")
    sent_at = datetime(2026, 12, 13, tzinfo=UTC)
    assert repo.save_review(draft.thread_id, review, sent_at) == draft
    assert repo.save_review(draft.thread_id, review, sent_at) == draft
    assert repo.list_simulated_sends() == (
        SimulatedSend(
            thread_id=draft.thread_id,
            owner_id=draft.owner_id,
            subject=draft.subject,
            body=draft.body,
            sent_at=sent_at,
        ),
    )
