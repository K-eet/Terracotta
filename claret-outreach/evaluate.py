"""Run the real agent and the last-message-direction baseline on both sets."""

import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from score import DATA, load_labels, load_predictions, read_json, score, validate_ids


def direction_baseline(mailboxes):
    predictions = {}
    for mailbox in mailboxes:
        sent_folder = next(
            f["id"] for f in mailbox["mailFolders"] if f["wellKnownName"] == "sentitems"
        )
        last = {}
        for message in sorted(mailbox["value"], key=lambda m: (m["sentDateTime"], m["id"])):
            last[message["conversationId"]] = message
        for tid, message in last.items():
            sent = message["parentFolderId"] == sent_folder
            predictions[tid] = {
                "status": "awaiting_reply" if sent else "live",
                "due_date": None,
            }
    return predictions


def main():
    sets = {
        name: load_labels(DATA / name)
        for name in ("labels_dev.json", "labels_heldout.json")
    }
    if sets["labels_dev.json"].keys() & sets["labels_heldout.json"].keys():
        raise ValueError("Dev and held-out labels must not share any thread IDs")
    baseline = direction_baseline(read_json(DATA / "mailbox.json")["mailboxes"])
    known_ids = set(baseline)
    for name, labels in sets.items():
        validate_ids(labels, known_ids, name)

    with TemporaryDirectory() as directory:
        json_path = Path(directory) / "predictions.json"
        csv_path = Path(directory) / "predictions.csv"
        subprocess.run(
            [
                sys.executable,
                "-m",
                "scripts.export_predictions",
                "--json",
                str(json_path),
                "--csv",
                str(csv_path),
            ],
            cwd=DATA.parent,
            check=True,
        )
        predictions = load_predictions(json_path)
    validate_ids(predictions, known_ids, "export", require_complete=True)
    print(f"Agent predictions cover {len(predictions)}/{len(known_ids)} mailbox threads")
    for name, labels in sets.items():
        print("\n=== Agent ===")
        score(predictions, labels, name)
        misses = [
            tid for tid, label in labels.items()
            if predictions[tid]["status"] != label["status"]
        ]
        print(f"Status misses: {len(misses)}")
        for tid in misses:
            print(f"  {tid}: {labels[tid]['status']} -> {predictions[tid]['status']}")

        print("\n=== Naive baseline: last-message direction ===")
        status_labels = {tid: {**label, "due_date": None} for tid, label in labels.items()}
        score(baseline, status_labels, name)


if __name__ == "__main__":
    main()
