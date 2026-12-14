import json
import os
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import pytest

from api.repository import SQLiteRepository
from scripts.import_sitesignal import main
from terracotta import sitesignal

FIXTURE = Path(__file__).with_name("sitesignal-handoff-v1.json")


def test_import_refuses_existing_app_database(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    app_db = tmp_path / "terracotta.sqlite3"
    SQLiteRepository(app_db).get_rules()
    before = app_db.read_bytes()

    with pytest.raises(SystemExit) as raised:
        main([str(FIXTURE), "--db", str(app_db)])

    assert raised.value.code == 1
    assert (
        "not an empty SQLite database or a SiteSignal ledger" in capsys.readouterr().err
    )
    assert app_db.read_bytes() == before


@pytest.mark.parametrize("via_symlink", [False, True])
def test_import_refuses_foreign_database_with_matching_table_names(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], via_symlink: bool
) -> None:
    foreign_db = tmp_path / "foreign.sqlite3"
    with closing(sqlite3.connect(foreign_db)) as db:
        db.execute(
            """CREATE TABLE accounts (
                id TEXT PRIMARY KEY NOT NULL, company_number TEXT NOT NULL,
                company_name TEXT NOT NULL, rank INTEGER NOT NULL, score REAL NOT NULL
            )"""
        )
        db.execute(
            """CREATE TABLE outreach_drafts (
                id TEXT PRIMARY KEY NOT NULL, account_id TEXT NOT NULL,
                status TEXT NOT NULL, subject TEXT NOT NULL, body TEXT NOT NULL
            )"""
        )
    before = foreign_db.read_bytes()
    destination = foreign_db
    if via_symlink:
        destination = tmp_path / "alias.sqlite3"
        destination.symlink_to(foreign_db)

    with pytest.raises(SystemExit) as raised:
        main([str(FIXTURE), "--db", str(destination)])

    assert raised.value.code == 1
    assert (
        "not an empty SQLite database or a SiteSignal ledger" in capsys.readouterr().err
    )
    assert foreign_db.read_bytes() == before


def create_interrupted_foreign_database(foreign_db: Path, mode: str) -> None:
    subprocess.run(
        [
            sys.executable,
            "-c",
            """
import os
import sqlite3
import sys

db = sqlite3.connect(sys.argv[1])
if sys.argv[2].startswith("wal"):
    db.execute("PRAGMA journal_mode = WAL")
db.execute("CREATE TABLE foreign_data (payload BLOB)")
db.executemany("INSERT INTO foreign_data VALUES (zeroblob(4096))", [()] * 8)
db.commit()
if sys.argv[2] == "rollback":
    db.execute("PRAGMA cache_size = 1")
    db.execute("UPDATE foreign_data SET payload = randomblob(4096)")
os._exit(0)
""",
            str(foreign_db),
            mode,
        ],
        check=True,
    )


@pytest.mark.parametrize("mode", ["wal", "wal-without-shm", "rollback"])
def test_import_refuses_foreign_database_without_touching_files(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], mode: str
) -> None:
    foreign_db = tmp_path / "foreign.sqlite3"
    create_interrupted_foreign_database(foreign_db, mode)
    journal = foreign_db.with_suffix(".sqlite3-journal")
    wal = foreign_db.with_suffix(".sqlite3-wal")
    shm = foreign_db.with_suffix(".sqlite3-shm")
    if mode == "rollback":
        assert journal.read_bytes().startswith(bytes.fromhex("d9d505f920a163d7"))
    else:
        assert wal.stat().st_size > 0
        assert shm.stat().st_size > 0
        if mode == "wal-without-shm":
            shm.unlink()
    before = {path.name: path.read_bytes() for path in tmp_path.iterdir()}

    with pytest.raises(SystemExit) as raised:
        main([str(FIXTURE), "--db", str(foreign_db)])

    assert raised.value.code == 1
    assert "Import failed:" in capsys.readouterr().err
    assert {path.name: path.read_bytes() for path in tmp_path.iterdir()} == before


def test_retargeted_symlink_cannot_redirect_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    checked = tmp_path / "ledger.sqlite3"
    checked.touch()
    alias = tmp_path / "alias.sqlite3"
    alias.symlink_to(checked)
    foreign = tmp_path / "foreign.sqlite3"
    create_interrupted_foreign_database(foreign, "wal")
    before = {path: path.read_bytes() for path in tmp_path.glob("foreign.sqlite3*")}
    assert len(before) == 3
    inspect = sitesignal.inspect_existing_ledger

    def inspect_then_retarget(path: Path) -> None:
        inspect(path)
        alias.unlink()
        alias.symlink_to(foreign)

    monkeypatch.setattr(sitesignal, "inspect_existing_ledger", inspect_then_retarget)

    try:
        added = sitesignal.import_handoff(FIXTURE, alias)
    finally:
        assert {
            path: path.read_bytes() for path in tmp_path.glob("foreign.sqlite3*")
        } == before
    assert added == 2
    with closing(sqlite3.connect(checked)) as db:
        assert db.execute("SELECT count(*) FROM accounts").fetchone() == (2,)


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="requires named pipes")
def test_import_refuses_fifo_without_blocking(tmp_path: Path) -> None:
    pipe = tmp_path / "ledger.sqlite3"
    os.mkfifo(pipe)
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "scripts.import_sitesignal",
            str(FIXTURE),
            "--db",
            str(pipe),
        ],
        capture_output=True,
        text=True,
        timeout=5,
    )
    assert result.returncode == 1
    assert "destination must be a regular file" in result.stderr


def test_import_reports_empty_database_argument(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)
    with pytest.raises(SystemExit) as raised:
        main([str(FIXTURE), "--db", ""])

    assert raised.value.code == 2
    assert "--db: ledger path must not be empty" in capsys.readouterr().err
    assert not list(tmp_path.iterdir())


def test_import_tracks_fixture_accounts_and_drafts_without_sending(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db_path = tmp_path / "ledger.sqlite3"
    args = [str(FIXTURE), "--db", str(db_path)]
    main(args)
    assert "Imported 2 new account(s) and 2 unsent draft(s)" in capsys.readouterr().out

    payload = json.loads(FIXTURE.read_text(encoding="utf-8"))
    with closing(sqlite3.connect(db_path)) as db:
        accounts = db.execute(
            "SELECT id, company_number, company_name, rank, score FROM accounts ORDER BY rank"
        ).fetchall()
        drafts = db.execute(
            """SELECT d.id, d.account_id, d.status, d.subject, d.body
               FROM outreach_drafts d JOIN accounts a ON d.account_id = a.id
               ORDER BY a.rank"""
        ).fetchall()
        tables = db.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name"
        ).fetchall()
    assert accounts == [
        (a["id"], a["company_number"], a["company_name"], a["rank"], a["score"])
        for a in payload["accounts"]
    ]
    assert drafts == [
        (a["draft"]["id"], a["id"], "draft", a["draft"]["subject"], a["draft"]["body"])
        for a in payload["accounts"]
    ]
    assert tables == [("accounts",), ("outreach_drafts",)]

    before = db_path.read_bytes()
    main(args)
    assert "Imported 0 new account(s) and 0 unsent draft(s)" in capsys.readouterr().out
    assert db_path.read_bytes() == before


def test_interrupted_ledger_reports_recovery_instructions(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    ledger = tmp_path / "ledger.sqlite3"
    args = [str(FIXTURE), "--db", str(ledger)]
    main(args)
    capsys.readouterr()
    subprocess.run(
        [
            sys.executable,
            "-c",
            """
import os
import sqlite3
import sys

db = sqlite3.connect(sys.argv[1])
db.execute("PRAGMA cache_size = 1")
db.execute("UPDATE outreach_drafts SET body = hex(randomblob(32768))")
os._exit(0)
""",
            str(ledger),
        ],
        check=True,
    )
    journal = ledger.with_suffix(".sqlite3-journal")
    assert journal.read_bytes().startswith(bytes.fromhex("d9d505f920a163d7"))
    before = {path.name: path.read_bytes() for path in tmp_path.iterdir()}

    with pytest.raises(SystemExit) as raised:
        main(args)

    assert raised.value.code == 1
    error = capsys.readouterr().err
    assert "needs SQLite rollback recovery" in error
    assert "only if this is a known SiteSignal ledger" in error
    assert "PRAGMA integrity_check" in error
    assert {path.name: path.read_bytes() for path in tmp_path.iterdir()} == before

    with closing(sqlite3.connect(ledger)) as db:
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
    main(args)
    assert "Imported 0 new account(s)" in capsys.readouterr().out


def test_import_treats_memory_sentinel_as_a_durable_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)
    main([str(FIXTURE.resolve()), "--db", ":memory:"])

    assert "Imported 2 new account(s)" in capsys.readouterr().out
    ledger = tmp_path / ":memory:"
    assert ledger.is_file()
    with closing(sqlite3.connect(ledger)) as db:
        assert db.execute("SELECT count(*) FROM outreach_drafts").fetchone() == (2,)


def test_later_import_preserves_existing_records(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db_path = tmp_path / "ledger.sqlite3"
    main([str(FIXTURE), "--db", str(db_path)])
    before = db_path.read_bytes()
    capsys.readouterr()

    payload = json.loads(FIXTURE.read_text(encoding="utf-8"))
    payload["accounts"][0]["score"] = 99.0
    payload["accounts"][0]["draft"]["body"] = "Different draft"
    updated = tmp_path / "updated.json"
    updated.write_text(json.dumps(payload), encoding="utf-8")
    main([str(updated), "--db", str(db_path)])
    assert "Imported 0 new account(s) and 0 unsent draft(s)" in capsys.readouterr().out
    assert db_path.read_bytes() == before


@pytest.mark.parametrize("error", ["schema_version", "status", "duplicate"])
def test_import_rejects_invalid_file_before_opening_database(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], error: str
) -> None:
    payload = json.loads(FIXTURE.read_text(encoding="utf-8"))
    if error == "schema_version":
        payload["schema_version"] = 2
    elif error == "status":
        payload["accounts"][1]["draft"]["status"] = "sent"
    else:
        payload["accounts"][1] = {**payload["accounts"][0], "rank": 2}
    invalid = tmp_path / "invalid.json"
    invalid.write_text(json.dumps(payload), encoding="utf-8")
    db_path = tmp_path / "ledger.sqlite3"
    with pytest.raises(SystemExit) as raised:
        main([str(invalid), "--db", str(db_path)])
    assert raised.value.code == 1
    assert error in capsys.readouterr().err
    assert not db_path.exists()


@pytest.mark.parametrize(
    ("key", "first_value", "last_value"),
    [("schema_version", "2", "1"), ("status", '"sent"', '"draft"')],
)
def test_import_rejects_duplicate_json_keys_before_opening_database(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    key: str,
    first_value: str,
    last_value: str,
) -> None:
    payload = FIXTURE.read_text(encoding="utf-8")
    field = f'"{key}": {last_value}'
    invalid = tmp_path / "invalid.json"
    invalid.write_text(
        payload.replace(field, f'"{key}": {first_value}, {field}', 1), encoding="utf-8"
    )
    db_path = tmp_path / "ledger.sqlite3"
    with pytest.raises(SystemExit) as raised:
        main([str(invalid), "--db", str(db_path)])

    assert raised.value.code == 1
    assert f"duplicate JSON key: {key!r}" in capsys.readouterr().err
    assert not db_path.exists()
