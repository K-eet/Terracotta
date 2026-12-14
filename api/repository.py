from contextlib import closing
from datetime import datetime
from pathlib import Path
from sqlite3 import Connection, connect
from typing import Protocol

from terracotta.contracts import Draft, DraftKind, DraftReview, Rules, SimulatedSend


class DraftAlreadySent(Exception):
    pass


class InvalidDraftApproval(Exception):
    pass


class Repository(Protocol):
    def get_rules(self) -> Rules: ...

    def save_rules(self, rules: Rules) -> None: ...

    def get_draft(self, thread_id: str, owner_id: str) -> Draft | None: ...

    def save_draft(self, draft: Draft) -> None: ...

    def save_review(
        self,
        thread_id: str,
        review: DraftReview,
        sent_at: datetime,
        *,
        expected_kind: DraftKind | None = None,
        expected_to_email: str | None = None,
    ) -> Draft | None: ...

    def list_simulated_sends(self) -> tuple[SimulatedSend, ...]: ...


class SQLiteRepository:
    def __init__(self, path: Path, *, default_rules: Rules | None = None) -> None:
        self.path = path
        self.default_rules = default_rules

    def get_rules(self) -> Rules:
        with closing(self._connect()) as db:
            row = db.execute("SELECT payload FROM rules WHERE id = 1").fetchone()
        if row is not None:
            return Rules.model_validate_json(row[0])
        return self.default_rules.model_copy() if self.default_rules else Rules()

    def save_rules(self, rules: Rules) -> None:
        with closing(self._connect()) as db, db:
            db.execute(
                "INSERT OR REPLACE INTO rules VALUES (1, ?)", (rules.model_dump_json(),)
            )

    def get_draft(self, thread_id: str, owner_id: str) -> Draft | None:
        with closing(self._connect()) as db:
            return self._read_draft(db, thread_id, owner_id)

    def save_draft(self, draft: Draft) -> None:
        with closing(self._connect()) as db, db:
            self._write_draft(db, draft)
            db.execute(
                "UPDATE simulated_sends SET is_current = 0 "
                "WHERE thread_id = ? AND owner_id = ? AND is_current = 1",
                (draft.thread_id, draft.owner_id),
            )

    def save_review(
        self,
        thread_id: str,
        review: DraftReview,
        sent_at: datetime,
        *,
        expected_kind: DraftKind | None = None,
        expected_to_email: str | None = None,
    ) -> Draft | None:
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            stored = self._read_draft(db, thread_id, review.owner_id)
            if stored is None:
                return None
            body = stored.body if review.body is None else review.body
            if stored.state == "approved":
                if review.state != "approved" or body != stored.body:
                    raise DraftAlreadySent()
                if (
                    stored.kind == "note"
                    or db.execute(
                        "SELECT 1 FROM simulated_sends "
                        "WHERE thread_id = ? AND owner_id = ? AND is_current = 1",
                        (thread_id, review.owner_id),
                    ).fetchone()
                ):
                    return stored
            if review.state == "approved":
                if expected_kind is not None and (
                    stored.kind != expected_kind
                    or (
                        expected_kind == "new_intro"
                        and stored.to_email != expected_to_email
                    )
                ):
                    raise InvalidDraftApproval(
                        "Draft no longer matches current thread action; regenerate before approving"
                    )
                if not body.strip():
                    raise InvalidDraftApproval("Draft body must not be blank")
                if stored.kind == "new_intro" and not stored.to_email:
                    raise InvalidDraftApproval("Referred contact email not matched")
            if stored.state == "approved":
                draft = stored
            else:
                draft = stored.model_copy(update={"body": body, "state": review.state})
                self._write_draft(db, draft)
            if draft.state == "approved" and draft.kind != "note":
                send = SimulatedSend(
                    thread_id=thread_id,
                    owner_id=draft.owner_id,
                    subject=draft.subject,
                    body=draft.body,
                    sent_at=sent_at,
                    kind=draft.kind,
                    to_email=draft.to_email,
                )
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
            return draft

    def list_simulated_sends(self) -> tuple[SimulatedSend, ...]:
        with closing(self._connect()) as db:
            rows = db.execute("SELECT payload FROM simulated_sends ORDER BY rowid")
            return tuple(SimulatedSend.model_validate_json(row[0]) for row in rows)

    @staticmethod
    def _read_draft(db: Connection, thread_id: str, owner_id: str) -> Draft | None:
        row = db.execute(
            "SELECT payload FROM drafts WHERE thread_id = ? AND owner_id = ?",
            (thread_id, owner_id),
        ).fetchone()
        return Draft.model_validate_json(row[0]) if row is not None else None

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

    def save_review(
        self,
        thread_id: str,
        review: DraftReview,
        sent_at: datetime,
        *,
        expected_kind: DraftKind | None = None,
        expected_to_email: str | None = None,
    ) -> Draft | None:
        raise NotImplementedError("Supabase adapter is not configured")

    def list_simulated_sends(self) -> tuple[SimulatedSend, ...]:
        raise NotImplementedError("Supabase adapter is not configured")
