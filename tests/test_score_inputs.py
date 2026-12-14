import json
import subprocess
import sys
from pathlib import Path

import pytest

from terracotta.dataset import DATA_DIR
from tests.conftest import Label


def _score(path: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(DATA_DIR / "score.py"), str(path), *args],
        capture_output=True,
        text=True,
    )


@pytest.mark.parametrize(
    ("name", "payload", "error"),
    [
        ("preds.json", "not JSON", "Expecting value"),
        ("preds.json", "null", "expected a JSON object"),
        ("preds.json", "[1]", "expected an object"),
        ("preds.json", '{"predictions": {}}', "wrapper must contain only a list"),
        ("preds.json", '[{"status":"live"}]', "missing or invalid thread_id"),
        ("preds.json", '[{"thread_id":9,"status":"live"}]', "invalid thread_id"),
        (
            "preds.json",
            '[{"id":"one","status":"live"},{"id":"one","status":"live"}]',
            "duplicate thread_id",
        ),
        ("preds.json", '{"one":"live","one":"declined"}', "duplicate JSON key"),
        ("preds.json", '{"one": {}}', "missing status"),
        ("preds.json", '{"one": null}', "status must be a string"),
        ("preds.json", '{"one": ["live"]}', "status must be a string"),
        ("preds.json", '{"one":"maybe"}', "unknown status"),
        ("preds.json", '{"one":{"status":"live","next_action":9}}', "next_action"),
        (
            "preds.json",
            '{"one":{"status":"live","due_date":"2026-12-13garbage"}}',
            "valid YYYY-MM-DD",
        ),
        (
            "preds.json",
            '{"one":{"status":"live","next_action":{"due_date":"2026-02-30"}}}',
            "valid YYYY-MM-DD",
        ),
        ("preds.json", '{"one":{"status":"live","due_date":123}}', "valid YYYY-MM-DD"),
        ("preds.json", '{"one":"live"}', "unknown thread ID"),
        (
            "preds.csv",
            "thread_id,status\none,live\none,declined\n",
            "duplicate thread_id",
        ),
        ("preds.csv", "thread_id\none\n", "CSV needs unique headers"),
        (
            "preds.csv",
            "thread_id,status,status\none,live,live\n",
            "CSV needs unique headers",
        ),
        (
            "preds.csv",
            "thread_id,status\none,live,extra\n",
            "unexpected extra CSV fields",
        ),
        ("preds.csv", "thread_id,status\n,live\n", "invalid thread_id"),
    ],
)
def test_rejects_malformed_predictions(
    tmp_path: Path, name: str, payload: str, error: str
) -> None:
    path = tmp_path / name
    path.write_text(payload)
    run = _score(path)
    assert run.returncode == 2
    assert error in run.stderr
    assert "Traceback" not in run.stderr


@pytest.mark.parametrize(
    ("labels_json", "error"),
    [
        ('{"labels":[]}', "nonempty labels list"),
        ('{"labels":[1]}', "expected an object"),
        ('{"labels":[{"thread_id":"one","status":[] }]}', "status must be a string"),
        ('{"labels":[{"thread_id":"one","status":"live"}]}', "unknown thread ID"),
        (
            '{"labels":[{"thread_id":"one","status":"live"},'
            '{"thread_id":"one","status":"live"}]}',
            "duplicate thread_id",
        ),
    ],
)
def test_rejects_malformed_labels(tmp_path: Path, labels_json: str, error: str) -> None:
    predictions = tmp_path / "predictions.json"
    predictions.write_text("{}")
    labels = tmp_path / "labels.json"
    labels.write_text(labels_json)
    run = _score(predictions, str(labels))
    assert run.returncode == 2
    assert error in run.stderr
    assert "Traceback" not in run.stderr


def test_missing_predictions_are_counted_wrong_unless_strict(
    tmp_path: Path, dev_labels: list[Label]
) -> None:
    label = dev_labels[0]
    path = tmp_path / "predictions.json"
    path.write_text(
        json.dumps(
            {
                "predictions": [
                    {
                        "conversationId": label.thread_id,
                        "status": label.status.replace("_", " ").upper(),
                        "next_action": {
                            "due_date": label.next_action.due_date.isoformat(),
                        },
                    }
                ],
            }
        )
    )
    run = _score(path)
    assert run.returncode == 0, run.stderr
    assert "39 missing, counted wrong" in run.stdout
    assert "Due dates matching the default rules: 1/1" in run.stdout
    assert "Due-date coverage: 1/40 labelled dates" in run.stdout
    assert "STATUS ACCURACY: 1/40 = 2.5%" in run.stdout
    strict = _score(path, "--require-complete")
    assert strict.returncode == 2
    assert "249 missing thread ID(s)" in strict.stderr


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig"])
def test_csv_ignores_text_next_action_but_scores_flat_date(
    tmp_path: Path, dev_labels: list[Label], encoding: str
) -> None:
    label = dev_labels[0]
    path = tmp_path / "predictions.csv"
    path.write_text(
        "thread_id,status,due_date,next_action\n"
        f"{label.thread_id},{label.status},{label.next_action.due_date},follow_up\n",
        encoding=encoding,
    )
    run = _score(path)
    assert run.returncode == 0, run.stderr
    assert "STATUS ACCURACY: 1/40 = 2.5%" in run.stdout
    assert "Due dates matching the default rules: 1/1" in run.stdout
    assert "Due-date coverage: 1/40 labelled dates" in run.stdout


@pytest.mark.parametrize("include_labelled_date", [False, True])
def test_due_date_coverage_excludes_status_only_labels(
    tmp_path: Path, dev_labels: list[Label], include_labelled_date: bool
) -> None:
    first, second = dev_labels[:2]
    labels = tmp_path / "labels.json"
    first_label = first.model_dump(mode="json", include={"thread_id", "status"})
    if include_labelled_date:
        first_label["next_action"] = {
            "due_date": first.next_action.due_date.isoformat()
        }
    labels.write_text(
        json.dumps(
            {
                "labels": [
                    first_label,
                    second.model_dump(mode="json", include={"thread_id", "status"}),
                ]
            }
        )
    )
    predictions = tmp_path / "predictions.json"
    predictions.write_text(
        json.dumps(
            {
                label.thread_id: {
                    "status": label.status,
                    "due_date": label.next_action.due_date.isoformat(),
                }
                for label in (first, second)
            }
        )
    )
    run = _score(predictions, str(labels))
    assert run.returncode == 0, run.stderr
    assert "STATUS ACCURACY: 2/2 = 100.0%" in run.stdout
    if include_labelled_date:
        assert "Due dates matching the default rules: 1/1" in run.stdout
        assert "Due-date coverage: 1/1 labelled dates" in run.stdout
    else:
        assert "Due dates matching" not in run.stdout
        assert "Due-date coverage" not in run.stdout
