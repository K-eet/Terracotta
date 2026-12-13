from contextlib import closing
from pathlib import Path
from sqlite3 import Connection, connect
from typing import Protocol

from api.simulated import SimulatedSend
from terracotta.contracts import Draft, Rules


class Repository(Protocol):
    def get_rules(self) -> Rules: ...

    def save_rules(self, rules: Rules) -> None: ...

    def get_draft(self, thread_id: str, owner_id: str) -> Draft | None: ...

    def save_draft(self, draft: Draft) -> None: ...

    def save_review(self, draft: Draft, send: SimulatedSend | None) -> None: ...

    def list_simulated_sends(self) -> tuple[SimulatedSend, ...]: ...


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
            self._write_draft(db, draft)
            db.execute(
                "UPDATE simulated_sends SET is_current = 0 "
                "WHERE thread_id = ? AND owner_id = ? AND is_current = 1",
                (draft.thread_id, draft.owner_id),
            )

    def save_review(self, draft: Draft, send: SimulatedSend | None) -> None:
        with closing(self._connect()) as db, db:
            self._write_draft(db, draft)
            if send is not None:
                db.execute(
                    "INSERT INTO simulated_sends (thread_id, owner_id, payload) "
                    "SELECT ?, ?, ? WHERE NOT EXISTS ("
                    "SELECT 1 FROM simulated_sends "
                    "WHERE thread_id = ? AND owner_id = ? AND is_current = 1)",
                    (
                        draft.thread_id,
                        draft.owner_id,
                        send.model_dump_json(),
                        draft.thread_id,
                        draft.owner_id,
                    ),
                )

    def list_simulated_sends(self) -> tuple[SimulatedSend, ...]:
        with closing(self._connect()) as db:
            rows = db.execute("SELECT payload FROM simulated_sends ORDER BY rowid")
            return tuple(SimulatedSend.model_validate_json(row[0]) for row in rows)

    @staticmethod
    def _write_draft(db: Connection, draft: Draft) -> None:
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
            db.execute(
                "CREATE TABLE IF NOT EXISTS simulated_sends "
                "(thread_id TEXT, owner_id TEXT, payload TEXT, "
                "is_current INTEGER NOT NULL DEFAULT 1)"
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

    def save_review(self, draft: Draft, send: SimulatedSend | None) -> None:
        raise NotImplementedError("Supabase adapter is not configured")

    def list_simulated_sends(self) -> tuple[SimulatedSend, ...]:
        raise NotImplementedError("Supabase adapter is not configured")
