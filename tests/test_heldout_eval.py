import json
import subprocess
import sys

from terracotta.dataset import DATA_DIR


def test_frozen_heldout_matches_sampler_and_excludes_dev() -> None:
    sample = json.loads(
        subprocess.check_output([sys.executable, str(DATA_DIR / "sample_heldout.py")])
    )
    heldout = json.loads((DATA_DIR / "labels_heldout.json").read_text())["labels"]
    dev = json.loads((DATA_DIR / "labels_dev.json").read_text())["labels"]

    assert len(sample) == len({row["thread_id"] for row in heldout}) == 60
    assert sample == [
        {key: row[key] for key in ("thread_id", "owner_id")} for row in heldout
    ]
    assert {row["thread_id"] for row in heldout}.isdisjoint(
        row["thread_id"] for row in dev
    )


def test_evaluation_reports_real_export_and_baseline_on_each_set() -> None:
    run = subprocess.run(
        [sys.executable, str(DATA_DIR / "evaluate.py")],
        check=True,
        capture_output=True,
        text=True,
    )
    assert "Agent predictions cover 250/250 mailbox threads" in run.stdout
    assert run.stdout.count("Labels: labels_dev.json (40 threads)") == 2
    assert run.stdout.count("Labels: labels_heldout.json (60 threads)") == 2
    assert run.stdout.count("=== Naive baseline: last-message direction ===") == 2
    assert run.stdout.count("Macro F1:") == 4
    assert run.stdout.count("Confusion (rows = truth, columns = prediction):") == 4
    assert run.stdout.count("Status misses:") == 2
    accuracy = [
        line for line in run.stdout.splitlines() if line.startswith("STATUS ACCURACY:")
    ]
    assert accuracy == [
        "STATUS ACCURACY: 40/40 = 100.0%",
        "STATUS ACCURACY: 19/40 = 47.5%",
        "STATUS ACCURACY: 60/60 = 100.0%",
        "STATUS ACCURACY: 37/60 = 61.7%",
    ]
    readme = (DATA_DIR / "README.md").read_text(encoding="utf-8").splitlines()
    assert (
        f"| Development | {accuracy[1].removeprefix('STATUS ACCURACY: ')} |" in readme
    )
    assert f"| Held-out | {accuracy[3].removeprefix('STATUS ACCURACY: ')} |" in readme
