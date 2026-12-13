from pathlib import Path

from api.repository import SQLiteRepository
from terracotta.contracts import Draft, Rules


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
