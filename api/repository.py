import json
from contextlib import closing
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from sqlite3 import Connection, Error, connect
from typing import Protocol

from terracotta.contracts import (
    Draft,
    DraftKind,
    DraftReview,
    Rules,
    RulesUpdate,
    SimulatedSend,
)


class DraftAlreadySent(Exception):
    pass


class DraftAlreadyDismissed(Exception):
    pass


class DraftFromFuture(Exception):
    pass


class InvalidDraftApproval(Exception):
    pass


@dataclass(frozen=True)
class _DraftRecord:
    draft: Draft
    created_as_of: date | None


class Repository(Protocol):
    def check_ready(self) -> None: ...

    def get_rules(self) -> Rules: ...

    def update_rules(self, update: RulesUpdate) -> Rules: ...

    def get_draft(self, thread_id: str, owner_id: str) -> Draft | None: ...

    def save_draft(self, draft: Draft, *, as_of: date | None = None) -> None: ...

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
    def __init__(
        self,
        path: Path,
        *,
        default_rules: Rules | None = None,
        legacy_draft_as_of: date | None = None,
    ) -> None:
        self.path = path
        self.default_rules = default_rules if default_rules is not None else Rules()
        self.legacy_draft_as_of = legacy_draft_as_of

    def check_ready(self) -> None:
        with closing(self._connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                db.execute("INSERT INTO rules (payload) VALUES (NULL)")
            finally:
                db.rollback()

    def get_rules(self) -> Rules:
        with closing(self._connect()) as db:
            return self._read_rules(db)

    def _read_rules(self, db: Connection) -> Rules:
        row = db.execute("SELECT payload FROM rules WHERE id = 1").fetchone()
        if row is not None:
            return Rules.model_validate_json(row[0])
        return self.default_rules.model_copy()

    def update_rules(self, update: RulesUpdate) -> Rules:
        changes = update.model_dump(exclude_unset=True)
        if not changes:
            return self.get_rules()
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            rules = self._read_rules(db).model_copy(update=changes)
            self._write_rules(db, rules)
            return rules

    def save_rules(self, rules: Rules) -> None:
        with closing(self._connect()) as db, db:
            self._write_rules(db, rules)

    @staticmethod
    def _write_rules(db: Connection, rules: Rules) -> None:
        db.execute(
            "INSERT OR REPLACE INTO rules VALUES (1, ?)", (rules.model_dump_json(),)
        )

    def get_draft(self, thread_id: str, owner_id: str) -> Draft | None:
        with closing(self._connect()) as db:
            record = self._read_draft(db, thread_id, owner_id)
            return record.draft if record else None

    def save_draft(self, draft: Draft, *, as_of: date | None = None) -> None:
        with closing(self._connect()) as db, db:
            self._write_draft(db, draft, as_of)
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
            record = self._read_draft(db, thread_id, review.owner_id)
            if record is None:
                return None
            stored = record.draft
            body = stored.body if review.body is None else review.body
            if stored.state == "dismissed":
                if review.state != "dismissed" or body != stored.body:
                    raise DraftAlreadyDismissed()
                return stored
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
                earliest = record.created_as_of or self.legacy_draft_as_of
                if (
                    review.state == "approved"
                    and earliest
                    and sent_at.date() < earliest
                ):
                    raise DraftFromFuture()
                draft = stored.model_copy(update={"body": body, "state": review.state})
            existing_send = None
            if draft.state == "approved" and draft.kind == "new_intro":
                matching_referral = (
                    "WHERE thread_id = ? AND owner_id = ? "
                    "AND json_extract(payload, '$.kind') = 'new_intro' "
                    "AND json_extract(payload, '$.to_email') = ? COLLATE NOCASE"
                )
                target = (thread_id, draft.owner_id, draft.to_email)
                row = db.execute(
                    f"SELECT payload FROM simulated_sends {matching_referral} "
                    "AND substr(json_extract(payload, '$.sent_at'), 1, 10) <= ? "
                    "ORDER BY rowid LIMIT 1",
                    (*target, sent_at.date().isoformat()),
                ).fetchone()
                if row is not None:
                    existing_send = SimulatedSend.model_validate_json(row[0])
                    if (draft.subject, draft.body) != (
                        existing_send.subject,
                        existing_send.body,
                    ):
                        raise DraftAlreadySent()
                else:
                    db.execute(
                        f"DELETE FROM simulated_sends {matching_referral}", target
                    )
            if draft != stored:
                self._write_draft(db, draft, record.created_as_of)
            if (
                draft.state == "approved"
                and draft.kind != "note"
                and existing_send is None
            ):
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
    def _read_draft(
        db: Connection, thread_id: str, owner_id: str
    ) -> _DraftRecord | None:
        row = db.execute(
            "SELECT payload FROM drafts WHERE thread_id = ? AND owner_id = ?",
            (thread_id, owner_id),
        ).fetchone()
        if row is None:
            return None
        payload = json.loads(row[0])
        saved_date = payload.pop("created_as_of", None)
        created_as_of = date.fromisoformat(saved_date) if saved_date else None
        return _DraftRecord(Draft.model_validate(payload), created_as_of)

    @staticmethod
    def _write_draft(db: Connection, draft: Draft, created_as_of: date | None) -> None:
        payload = draft.model_dump(mode="json")
        if created_as_of is not None:
            payload["created_as_of"] = created_as_of.isoformat()
        db.execute(
            "INSERT OR REPLACE INTO drafts VALUES (?, ?, ?)",
            (draft.thread_id, draft.owner_id, json.dumps(payload)),
        )

    def _connect(self) -> Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        db = connect(self.path)
        try:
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
        except Error:
            db.close()
            raise
        return db


class SupabaseRepository:
    def check_ready(self) -> None:
        raise NotImplementedError("Supabase adapter is not configured")

    def get_rules(self) -> Rules:
        raise NotImplementedError("Supabase adapter is not configured")

    def update_rules(self, update: RulesUpdate) -> Rules:
        raise NotImplementedError("Supabase adapter is not configured")

    def get_draft(self, thread_id: str, owner_id: str) -> Draft | None:
        raise NotImplementedError("Supabase adapter is not configured")

    def save_draft(self, draft: Draft, *, as_of: date | None = None) -> None:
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
