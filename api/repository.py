from contextlib import closing
from pathlib import Path
from sqlite3 import Connection, connect
from typing import Protocol

from terracotta.contracts import Draft, Rules


class Repository(Protocol):
    def get_rules(self) -> Rules: ...

    def save_rules(self, rules: Rules) -> None: ...

    def get_draft(self, thread_id: str, owner_id: str) -> Draft | None: ...

    def save_draft(self, draft: Draft) -> None: ...


class SQLiteRepository:
    def __init__(self, path: Path) -> None:
        self.path = path

    def get_rules(self) -> Rules:
        with closing(self._connect()) as db:
            row = db.execute("SELECT payload FROM rules WHERE id = 1").fetchone()
        return Rules.model_validate_json(row[0]) if row is not None else Rules()

    def save_rules(self, rules: Rules) -> None:
        with closing(self._connect()) as db, db:
            db.execute(
                "INSERT OR REPLACE INTO rules VALUES (1, ?)", (rules.model_dump_json(),)
            )

    def get_draft(self, thread_id: str, owner_id: str) -> Draft | None:
        with closing(self._connect()) as db:
            row = db.execute(
                "SELECT payload FROM drafts WHERE thread_id = ? AND owner_id = ?",
                (thread_id, owner_id),
            ).fetchone()
        return Draft.model_validate_json(row[0]) if row is not None else None

    def save_draft(self, draft: Draft) -> None:
        with closing(self._connect()) as db, db:
            db.execute(
                "INSERT OR REPLACE INTO drafts VALUES (?, ?, ?)",
                (draft.thread_id, draft.owner_id, draft.model_dump_json()),
            )

    def _connect(self) -> Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        db = connect(self.path)
        with db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS rules (id INTEGER PRIMARY KEY, payload TEXT)"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS drafts (thread_id TEXT, owner_id TEXT, payload TEXT, "
                "PRIMARY KEY (thread_id, owner_id))"
            )
        return db


class SupabaseRepository:
    def get_rules(self) -> Rules:
        raise NotImplementedError("Supabase adapter is not configured")

    def save_rules(self, rules: Rules) -> None:
        raise NotImplementedError("Supabase adapter is not configured")

    def get_draft(self, thread_id: str, owner_id: str) -> Draft | None:
        raise NotImplementedError("Supabase adapter is not configured")

    def save_draft(self, draft: Draft) -> None:
        raise NotImplementedError("Supabase adapter is not configured")
