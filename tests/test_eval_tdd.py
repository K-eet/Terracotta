import csv
import json
import subprocess
import sys
from datetime import date
from pathlib import Path

import pytest

from scripts.export_predictions import export_predictions
from terracotta.contracts import NextAction, ThreadAssessment
from terracotta.dataset import DATA_DIR, Dataset
from tests.conftest import Label

pytestmark = pytest.mark.xfail(
    strict=True, reason="TDD: eval", raises=NotImplementedError
)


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
