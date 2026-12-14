import json
from contextlib import closing
from pathlib import Path
from sqlite3 import connect
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

NonBlank = Annotated[str, StringConstraints(pattern=r"\S")]


class HandoffRecord(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class OutreachDraft(HandoffRecord):
    id: str
    status: Literal["draft"]
    subject: NonBlank
    body: NonBlank


class Account(HandoffRecord):
    id: str
    company_number: Annotated[str, StringConstraints(pattern=r"^[A-Z0-9]{8}$")]
    company_name: NonBlank
    rank: Annotated[int, Field(ge=1)]
    score: Annotated[float, Field(ge=0, le=100)]
    draft: OutreachDraft

    @model_validator(mode="after")
    def check_ids(self) -> Self:
        if self.id != f"companies-house:{self.company_number}":
            raise ValueError("account ID must match the company number")
        if self.draft.id != f"{self.id}:first-outreach":
            raise ValueError("first-outreach ID must match the account ID")
        return self


class Handoff(HandoffRecord):
    schema_version: Annotated[int, Field(ge=1, le=1)]
    accounts: list[Account]

    @model_validator(mode="after")
    def check_ranking(self) -> Self:
        seen: set[str] = set()
        for rank, account in enumerate(self.accounts, start=1):
            if account.rank != rank:
                raise ValueError("account ranks must be consecutive and in order")
            if account.id in seen:
                raise ValueError(f"duplicate account ID: {account.id}")
            seen.add(account.id)
        return self


def reject_duplicate_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key!r}")
        result[key] = value
    return result


def import_handoff(source: Path, database: Path) -> int:
    """Record new accounts and their drafts in one local transaction."""
    payload = json.loads(
        source.read_text(encoding="utf-8"), object_pairs_hook=reject_duplicate_keys
    )
    handoff = Handoff.model_validate(payload)
    database.parent.mkdir(parents=True, exist_ok=True)
    added = 0
    with closing(connect(database)) as db, db:
        db.execute("PRAGMA foreign_keys = ON")
        db.execute("BEGIN IMMEDIATE")
        schema_objects = set(
            db.execute(
                "SELECT type, name FROM sqlite_schema WHERE name NOT GLOB 'sqlite_*'"
            )
        )
        if schema_objects and schema_objects != {
            ("table", "accounts"),
            ("table", "outreach_drafts"),
        }:
            raise ValueError(
                "destination is not an empty SQLite database or a SiteSignal ledger"
            )
        db.execute(
            """CREATE TABLE IF NOT EXISTS accounts (
                id TEXT PRIMARY KEY NOT NULL,
                company_number TEXT NOT NULL,
                company_name TEXT NOT NULL,
                rank INTEGER NOT NULL,
                score REAL NOT NULL
            )"""
        )
        db.execute(
            """CREATE TABLE IF NOT EXISTS outreach_drafts (
                id TEXT PRIMARY KEY NOT NULL,
                account_id TEXT NOT NULL UNIQUE REFERENCES accounts(id),
                status TEXT NOT NULL CHECK (status = 'draft'),
                subject TEXT NOT NULL,
                body TEXT NOT NULL
            )"""
        )
        for account in handoff.accounts:
            inserted = db.execute(
                """INSERT INTO accounts (id, company_number, company_name, rank, score)
                   VALUES (?, ?, ?, ?, ?) ON CONFLICT (id) DO NOTHING""",
                (
                    account.id,
                    account.company_number,
                    account.company_name,
                    account.rank,
                    account.score,
                ),
            ).rowcount
            if not inserted:
                continue
            draft = account.draft
            db.execute(
                """INSERT INTO outreach_drafts (id, account_id, status, subject, body)
                   VALUES (?, ?, ?, ?, ?)""",
                (draft.id, account.id, draft.status, draft.subject, draft.body),
            )
            added += 1
    return added
