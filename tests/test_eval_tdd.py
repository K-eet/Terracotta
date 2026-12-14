import csv
import json
import shutil
import subprocess
import sys
from datetime import date
from pathlib import Path

import pytest

from scripts import export_predictions as export_cli
from scripts.export_predictions import export_predictions
from terracotta.agent import assess
from terracotta.contracts import NextAction, Rules, ThreadAssessment
from terracotta.dataset import DATA_DIR, Dataset
from tests.conftest import Label


def test_documented_export_and_score_commands_run_from_repo_root() -> None:
    shell = shutil.which("bash")
    if shell is None or shutil.which("uv") is None:
        pytest.skip("Scoring example requires Bash and uv")

    guide = (DATA_DIR / "README.md").read_text(encoding="utf-8")
    scoring = guide.split("## Scoring\n", 1)[1]
    commands = scoring.split("```bash\n", 1)[1].split("\n```", 1)[0]
    run = subprocess.run(
        [shell, "-e"],
        input=commands,
        cwd=DATA_DIR.parent,
        text=True,
        capture_output=True,
        check=False,
    )

    assert run.returncode == 0, run.stderr
    assert "STATUS ACCURACY: 40/40 = 100.0%" in run.stdout
    assert "STATUS ACCURACY: 60/60 = 100.0%" in run.stdout


def test_both_exports_cover_every_thread_and_score(
    dataset: Dataset, dev_labels: list[Label], tmp_path: Path
) -> None:
    by_id = {label.thread_id: label for label in dev_labels}
    assessments = []
    for mailbox in dataset.mailbox.mailboxes:
        for thread_id in sorted({message.conversationId for message in mailbox.value}):
            label = by_id.get(thread_id)
            assessments.append(
                ThreadAssessment(
                    thread_id=thread_id,
                    owner_id=mailbox.user_id,
                    status=label.status if label else "awaiting_reply",
                    next_action=label.next_action
                    if label
                    else NextAction(
                        action="follow_up",
                        due_date=date(2026, 12, 13),
                        reason="Synthetic export fixture",
                    ),
                )
            )

    json_path, csv_path = tmp_path / "predictions.json", tmp_path / "predictions.csv"
    export_predictions(assessments, json_path=json_path, csv_path=csv_path)
    predictions = json.loads(json_path.read_text())
    assert len(predictions) == 250 and set(predictions) == dataset.thread_ids
    with csv_path.open(newline="") as handle:
        rows = list(csv.DictReader(handle))
    assert len(rows) == 250 and {row["thread_id"] for row in rows} == dataset.thread_ids
    fields = ("status", "due_date", "action")
    expected = {
        item.thread_id: (
            item.status,
            item.next_action.due_date.isoformat(),
            item.next_action.action,
        )
        for item in assessments
    }
    assert {
        key: tuple(value[field] for field in fields)
        for key, value in predictions.items()
    } == expected
    assert {
        row["thread_id"]: tuple(row[field] for field in fields) for row in rows
    } == expected
    for output in (json_path, csv_path):
        run = subprocess.run(
            [sys.executable, str(DATA_DIR / "score.py"), str(output)],
            check=True,
            capture_output=True,
            text=True,
        )
        assert "Predictions matched: 40/40" in run.stdout
        assert "STATUS ACCURACY: 40/40 = 100.0%" in run.stdout
        assert "Due dates matching the default rules: 40/40" in run.stdout


def _assessment(thread_id: str) -> ThreadAssessment:
    return ThreadAssessment(
        thread_id=thread_id,
        owner_id="owner",
        status="awaiting_reply",
        next_action=NextAction(
            action="follow_up", due_date=date(2026, 12, 13), reason="Export fixture"
        ),
    )


def test_export_rejects_duplicate_thread_ids(tmp_path: Path) -> None:
    json_path, csv_path = tmp_path / "predictions.json", tmp_path / "predictions.csv"
    with pytest.raises(ValueError, match="duplicate"):
        export_predictions(
            [_assessment("one"), _assessment("one")],
            json_path=json_path,
            csv_path=csv_path,
        )
    assert not json_path.exists() and not csv_path.exists()


def test_export_sorts_output_and_creates_parent_directories(tmp_path: Path) -> None:
    json_path = tmp_path / "json" / "nested" / "predictions.json"
    csv_path = tmp_path / "csv" / "nested" / "predictions.csv"
    assessments = [_assessment("b"), _assessment("a")]
    export_predictions(assessments, json_path=json_path, csv_path=csv_path)
    json_output, csv_output = json_path.read_bytes(), csv_path.read_bytes()
    assert list(json.loads(json_output)) == ["a", "b"]
    with csv_path.open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        assert reader.fieldnames == ["thread_id", "status", "due_date", "action"]
        assert [row["thread_id"] for row in reader] == ["a", "b"]
    export_predictions(assessments[::-1], json_path=json_path, csv_path=csv_path)
    assert (json_path.read_bytes(), csv_path.read_bytes()) == (json_output, csv_output)


def test_export_empty_assessments(tmp_path: Path) -> None:
    json_path, csv_path = tmp_path / "predictions.json", tmp_path / "predictions.csv"
    export_predictions([], json_path=json_path, csv_path=csv_path)
    assert json_path.read_text(encoding="utf-8") == "{}\n"
    assert csv_path.read_text(encoding="utf-8") == "thread_id,status,due_date,action\n"


@pytest.mark.parametrize("mismatch", [None, "missing", "unexpected"])
def test_main_exports_only_with_complete_thread_coverage(
    dataset: Dataset,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mismatch: str | None,
) -> None:
    json_path, csv_path = tmp_path / "predictions.json", tmp_path / "predictions.csv"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "export_predictions",
            "--data",
            str(DATA_DIR),
            "--json",
            str(json_path),
            "--csv",
            str(csv_path),
        ],
    )

    def fake_assess(
        data: Dataset, *, as_of: date, rules: Rules
    ) -> list[ThreadAssessment]:
        assert data == dataset
        assert as_of == dataset.team.lender.today
        assert rules == Rules(bank_holidays=dataset.team.lender.bank_holidays)
        thread_ids = sorted(data.thread_ids)
        if mismatch == "missing":
            thread_ids.pop()
        elif mismatch == "unexpected":
            thread_ids.append("unexpected-thread")
        return [_assessment(thread_id) for thread_id in thread_ids]

    monkeypatch.setattr(export_cli, "assess", fake_assess)
    if mismatch:
        with pytest.raises(ValueError, match=mismatch):
            export_cli.main()
        assert not json_path.exists() and not csv_path.exists()
    else:
        export_cli.main()
        assert (
            set(json.loads(json_path.read_text(encoding="utf-8"))) == dataset.thread_ids
        )
        with csv_path.open(encoding="utf-8", newline="") as handle:
            assert {
                row["thread_id"] for row in csv.DictReader(handle)
            } == dataset.thread_ids


def test_cli_accepts_alternate_date_and_calendar(
    dataset: Dataset, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    as_of = min(
        message.sentDateTime.date()
        for box in dataset.mailbox.mailboxes
        for message in box.value
    )
    json_path = tmp_path / "predictions.json"

    def with_calendar(
        data: Dataset, *, as_of: date, rules: Rules
    ) -> list[ThreadAssessment]:
        assert rules.bank_holidays == (date(2027, 2, 2),)
        return assess(data, as_of=as_of, rules=rules)

    monkeypatch.setattr(export_cli, "assess", with_calendar)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "export_predictions",
            "--as-of",
            as_of.isoformat(),
            "--bank-holidays",
            "2027-02-02",
            "--json",
            str(json_path),
            "--csv",
            str(tmp_path / "predictions.csv"),
        ],
    )
    export_cli.main()
    assert set(json.loads(json_path.read_text())) == dataset.thread_ids_at(as_of)
    assert 0 < len(dataset.thread_ids_at(as_of)) < len(dataset.thread_ids)
