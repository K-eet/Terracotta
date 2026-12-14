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
        last_by_thread = {}
        messages = sorted(mailbox["value"], key=lambda m: (m["sentDateTime"], m["id"]))
        for message in messages:
            last_by_thread[message["conversationId"]] = message
        for thread_id, message in last_by_thread.items():
            sent = message["parentFolderId"] == sent_folder
            predictions[thread_id] = {
                "status": "awaiting_reply" if sent else "live",
                "due_date": None,
            }
    return predictions


def export_agent_predictions():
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
        return load_predictions(json_path)


def main():
    dev_path = DATA / "labels_dev.json"
    heldout_path = DATA / "labels_heldout.json"
    dev_labels = load_labels(dev_path)
    heldout_labels = load_labels(heldout_path)
    if dev_labels.keys() & heldout_labels.keys():
        raise ValueError("Dev and held-out labels must not share any thread IDs")

    label_sets = {dev_path.name: dev_labels, heldout_path.name: heldout_labels}
    baseline = direction_baseline(read_json(DATA / "mailbox.json")["mailboxes"])
    known_ids = set(baseline)
    for name, labels in label_sets.items():
        validate_ids(labels, known_ids, name)

    predictions = export_agent_predictions()
    validate_ids(predictions, known_ids, "export", require_complete=True)
    print(f"Agent predictions cover {len(predictions)}/{len(known_ids)} mailbox threads")
    for name, labels in label_sets.items():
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
