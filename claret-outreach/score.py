#!/usr/bin/env python3
"""Score thread-status predictions for the Claret Capital outreach track.

    python3 score.py predictions.json                 # scores against labels_dev.json (40 threads)
    python3 score.py predictions.json labels.json     # judges run this with the held-out labels

predictions.json can be any of:
    {"<thread_id>": "awaiting_reply", ...}
    {"<thread_id>": {"status": "live", "due_date": "2026-12-15", ...}, ...}
    [{"thread_id": "...", "status": "...", "due_date": "..."}, ...]
    {"predictions": [ ...same list... ]}
A CSV with columns thread_id,status[,due_date] also works.

thread_id is the Graph conversationId. Status names are case-insensitive, and the display
names from the brief ("Awaiting reply", "Bounced / OOO", ...) are accepted.

The score is status accuracy over every labelled thread; a labelled thread with no prediction
counts as wrong. Pass --require-complete to require every mailbox thread. Due-date agreement
and coverage are reported for information only.
Python 3.8+, standard library only.
"""
import argparse
import csv
import json
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

DATA = Path(__file__).resolve().parent
STATUSES = ["awaiting_reply", "live", "meeting_booked", "not_now", "referred", "declined", "bounced_ooo"]
ALIASES = {
    "awaiting": "awaiting_reply", "awaiting reply": "awaiting_reply", "awaiting_reply": "awaiting_reply",
    "live": "live", "meeting": "meeting_booked", "meeting booked": "meeting_booked", "meeting_booked": "meeting_booked",
    "not now": "not_now", "not_now": "not_now", "notnow": "not_now",
    "referred": "referred", "declined": "declined",
    "bounced": "bounced_ooo", "ooo": "bounced_ooo", "out of office": "bounced_ooo", "bounced / ooo": "bounced_ooo",
    "bounced/ooo": "bounced_ooo", "bounced_ooo": "bounced_ooo", "bounced / out of office": "bounced_ooo",
    "bounced_or_ooo": "bounced_ooo",
}


def checked_status(value, where):
    if not isinstance(value, str):
        raise ValueError(f"{where}: status must be a string")
    key = " ".join(value.strip().lower().replace("-", " ").split())
    status = ALIASES.get(key, ALIASES.get(key.replace(" ", "_")))
    if status is None:
        raise ValueError(f"{where}: unknown status {value!r}")
    return status


def checked_due(value, where):
    if value is None:
        return None
    if isinstance(value, str):
        try:
            if date.fromisoformat(value).isoformat() == value:
                return value
        except ValueError:
            pass
    raise ValueError(f"{where}: due_date must be a valid YYYY-MM-DD date")


def unique_object(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError(f"duplicate JSON key {key!r}")
        obj[key] = value
    return obj


def read_json(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_object)
    except ValueError as exc:
        raise ValueError(f"{path.name}: {exc}") from exc


def add_row(out, thread_id, row, where):
    if not isinstance(thread_id, str) or not thread_id.strip():
        raise ValueError(f"{where}: missing or invalid thread_id (expected a nonempty string)")
    if thread_id in out:
        raise ValueError(f"{where}: duplicate thread_id {thread_id!r}")
    where = f"{where} ({thread_id})"
    if "status" not in row:
        raise ValueError(f"{where}: missing status")
    status = checked_status(row["status"], where)
    action = row.get("next_action")
    if action is not None and not isinstance(action, dict):
        raise ValueError(f"{where}: next_action must be an object")
    flat_due = checked_due(row.get("due_date"), where)
    nested_due = checked_due((action or {}).get("due_date"), where)
    out[thread_id] = {"status": status, "due_date": flat_due or nested_due}


def load_csv_predictions(path):
    predictions = {}
    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle, strict=True)
        fields = reader.fieldnames or []
        if len(fields) != len(set(fields)) or not {"thread_id", "status"} <= set(fields):
            raise ValueError(f"{path.name}: CSV needs unique headers including thread_id and status")
        for row in reader:
            where = f"{path.name}:{reader.line_num}"
            if None in row:
                raise ValueError(f"{where}: unexpected extra CSV fields")
            scoring_fields = {
                "status": row["status"],
                "due_date": (row.get("due_date") or "").strip() or None,
            }
            add_row(predictions, (row["thread_id"] or "").strip(), scoring_fields, where)
    return predictions


def load_predictions(path):
    path = Path(path)
    if path.suffix.lower() == ".csv":
        return load_csv_predictions(path)

    predictions = {}
    data = read_json(path)
    if isinstance(data, dict) and "predictions" in data:
        if set(data) != {"predictions"} or not isinstance(data["predictions"], list):
            raise ValueError(f"{path.name}: predictions wrapper must contain only a list")
        data = data["predictions"]
    if isinstance(data, list):
        for i, row in enumerate(data, 1):
            where = f"{path.name} row {i}"
            if not isinstance(row, dict):
                raise ValueError(f"{where}: expected an object")
            tid = next((row[k] for k in ("thread_id", "conversationId", "id") if k in row), None)
            add_row(predictions, tid, row, where)
    elif isinstance(data, dict):
        for tid, value in data.items():
            row = value if isinstance(value, dict) else {"status": value}
            add_row(predictions, tid, row, path.name)
    else:
        raise ValueError(f"{path.name}: expected a JSON object, a JSON list or a CSV")
    return predictions


def load_labels(path):
    data = read_json(path)
    if not isinstance(data, dict) or not isinstance(data.get("labels"), list) or not data["labels"]:
        raise ValueError(f"{path.name}: expected an object with a nonempty labels list")
    labels = {}
    for i, row in enumerate(data["labels"], 1):
        where = f"{path.name} row {i}"
        if not isinstance(row, dict):
            raise ValueError(f"{where}: expected an object")
        add_row(labels, row.get("thread_id"), row, where)
    return labels


def mailbox_ids():
    return {
        message["conversationId"]
        for mailbox in read_json(DATA / "mailbox.json")["mailboxes"]
        for message in mailbox["value"]
    }


def validate_ids(rows, known_ids, name, *, require_complete=False):
    if unknown := rows.keys() - known_ids:
        raise ValueError(f"{name}: {len(unknown)} unknown thread ID(s), first: {min(unknown)!r}")
    if require_complete and (missing := known_ids - rows.keys()):
        raise ValueError(f"{name}: {len(missing)} missing thread ID(s), first: {min(missing)!r}")


def score(preds, labels, name):
    correct, missing, due_hits, due_n, due_expected = 0, 0, 0, 0, 0
    confusion = defaultdict(Counter)
    for tid, lab in labels.items():
        truth = lab["status"]
        pr = preds.get(tid)
        guess = pr["status"] if pr is not None else "(missing)"
        missing += pr is None
        confusion[truth][guess] += 1
        correct += guess == truth
        if lab["due_date"] is not None:
            due_expected += 1
            if pr is not None and pr["due_date"] is not None:
                due_n += 1
                due_hits += pr["due_date"] == lab["due_date"]

    n = len(labels)
    print(f"Labels: {name} ({n} threads)")
    print(f"Predictions matched: {n - missing}/{n}" + (f"  ({missing} missing, counted wrong)" if missing else ""))
    print()
    print(f"{'status':<16}{'n':>4}{'precision':>11}{'recall':>8}{'f1':>6}")
    f1s = []
    for s in STATUSES:
        tp = confusion[s][s]
        support = sum(confusion[s].values())
        predicted = sum(confusion[t][s] for t in confusion)
        prec = tp / predicted if predicted else 0.0
        rec = tp / support if support else 0.0
        f1 = 2 * prec * rec / (prec + rec) if prec + rec else 0.0
        if support:
            f1s.append(f1)
        print(f"{s:<16}{support:>4}{prec:>11.2f}{rec:>8.2f}{f1:>6.2f}")
    print()
    print("Confusion (rows = truth, columns = prediction):")
    cols = STATUSES + (["(missing)"] if missing else [])
    short = {s: s[:8] for s in cols}
    print(" " * 16 + "".join(f"{short[c]:>10}" for c in cols))
    for s in STATUSES:
        if sum(confusion[s].values()):
            print(f"{s:<16}" + "".join(f"{confusion[s][c]:>10}" for c in cols))
    print()
    if due_expected:
        print(f"Due dates matching the default rules: {due_hits}/{due_n} (information only)")
        print(f"Due-date coverage: {due_n}/{due_expected} labelled dates")
    print(f"Macro F1: {sum(f1s) / len(f1s):.3f}")
    print(f"STATUS ACCURACY: {correct}/{n} = {correct / n:.1%}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("predictions", type=Path)
    parser.add_argument("labels", type=Path, nargs="?", default=DATA / "labels_dev.json")
    parser.add_argument("--require-complete", action="store_true", help="require predictions for every mailbox thread")
    args = parser.parse_args()
    try:
        preds = load_predictions(args.predictions)
        labels = load_labels(args.labels)
        known_ids = mailbox_ids()
        validate_ids(preds, known_ids, args.predictions.name, require_complete=args.require_complete)
        validate_ids(labels, known_ids, args.labels.name)
    except (ValueError, OSError, csv.Error) as exc:
        parser.exit(2, f"Could not score: {exc}\n")
    score(preds, labels, args.labels.name)


if __name__ == "__main__":
    main()
