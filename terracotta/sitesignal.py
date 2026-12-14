import json
from contextlib import closing
from os.path import realpath
from pathlib import Path
from sqlite3 import SQLITE_READONLY_ROLLBACK, Connection, OperationalError, connect
from stat import S_ISREG
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

NonBlank = Annotated[str, StringConstraints(pattern=r"\S")]
LEDGER_SCHEMA = (
    """CREATE TABLE accounts (
        id TEXT PRIMARY KEY NOT NULL,
        company_number TEXT NOT NULL,
        company_name TEXT NOT NULL,
        rank INTEGER NOT NULL,
        score REAL NOT NULL
    )""",
    """CREATE TABLE outreach_drafts (
        id TEXT PRIMARY KEY NOT NULL,
        account_id TEXT NOT NULL UNIQUE REFERENCES accounts(id),
        status TEXT NOT NULL CHECK (status = 'draft'),
        subject TEXT NOT NULL,
        body TEXT NOT NULL
    )""",
)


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


def has_ledger_schema(db: Connection) -> bool:
    schema = {
        " ".join(sql.split())
        for (sql,) in db.execute(
            "SELECT sql FROM sqlite_schema WHERE name NOT GLOB 'sqlite_*'"
        )
    }
    if schema and schema != {" ".join(sql.split()) for sql in LEDGER_SCHEMA}:
        raise ValueError(
            "destination is not an empty SQLite database or a SiteSignal ledger"
        )
    return bool(schema)


def inspect_existing_ledger(database: Path) -> None:
    try:
        mode = database.stat().st_mode
    except FileNotFoundError:
        return
    if not S_ISREG(mode):
        raise ValueError("destination must be a regular file")
    with database.open("rb") as file:
        header = file.read(20)

    # A WAL reader can write the shared-memory index even in mode=ro.
    if header.startswith(b"SQLite format 3\x00") and 2 in header[18:20]:
        raise ValueError("destination uses WAL mode; choose a separate non-WAL ledger")
    try:
        with closing(connect(f"{database.as_uri()}?mode=ro", uri=True)) as db:
            has_ledger_schema(db)
    except OperationalError as error:
        if error.sqlite_errorcode != SQLITE_READONLY_ROLLBACK:
            raise
        raise ValueError(
            "destination needs SQLite rollback recovery; only if this is a known "
            "SiteSignal ledger, open it in writable SQLite, run PRAGMA integrity_check, "
            "then retry. Otherwise, choose a separate ledger."
        ) from error


def import_handoff(source: Path, database: Path) -> int:
    """Record new accounts and their drafts in one local transaction."""
    payload = json.loads(
        source.read_text(encoding="utf-8"), object_pairs_hook=reject_duplicate_keys
    )
    handoff = Handoff.model_validate(payload)
    database = Path(realpath(database))
    inspect_existing_ledger(database)
    database.parent.mkdir(parents=True, exist_ok=True)
    added = 0
    with closing(connect(database)) as db, db:
        db.execute("PRAGMA foreign_keys = ON")
        db.execute("BEGIN IMMEDIATE")
        if not has_ledger_schema(db):
            for statement in LEDGER_SCHEMA:
                db.execute(statement)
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
