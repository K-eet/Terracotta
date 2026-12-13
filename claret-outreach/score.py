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
counts as wrong. Due-date agreement with the default rules is reported for information only.
Python 3.8+, standard library only.
"""
import csv
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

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


def norm(s):
    if s is None:
        return None
    k = " ".join(str(s).strip().lower().replace("-", " ").split())
    return ALIASES.get(k, ALIASES.get(k.replace(" ", "_"), k))


def load_predictions(path):
    p = Path(path)
    out = {}
    if p.suffix.lower() == ".csv":
        with p.open(newline="") as f:
            for row in csv.DictReader(f):
                out[row["thread_id"].strip()] = {"status": norm(row.get("status")), "due_date": (row.get("due_date") or "").strip() or None}
        return out
    data = json.loads(p.read_text())
    if isinstance(data, dict) and "predictions" in data:
        data = data["predictions"]
    if isinstance(data, list):
        for row in data:
            tid = row.get("thread_id") or row.get("conversationId") or row.get("id")
            due = row.get("due_date") or (row.get("next_action") or {}).get("due_date")
            out[tid] = {"status": norm(row.get("status")), "due_date": due}
    elif isinstance(data, dict):
        for tid, v in data.items():
            if isinstance(v, dict):
                due = v.get("due_date") or (v.get("next_action") or {}).get("due_date")
                out[tid] = {"status": norm(v.get("status")), "due_date": due}
            else:
                out[tid] = {"status": norm(v), "due_date": None}
    else:
        sys.exit("Could not read predictions: expected a JSON object, a JSON list or a CSV.")
    return out


def main():
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    preds = load_predictions(sys.argv[1])
    labels_path = Path(sys.argv[2]) if len(sys.argv) > 2 else Path(__file__).with_name("labels_dev.json")
    labels = json.loads(labels_path.read_text())["labels"]

    correct, missing, due_hits, due_n = 0, 0, 0, 0
    confusion = defaultdict(Counter)
    unknown = Counter()
    for lab in labels:
        tid, truth = lab["thread_id"], lab["status"]
        pr = preds.get(tid)
        guess = pr["status"] if pr else None
        if pr is None:
            missing += 1
            guess = "(missing)"
        elif guess not in STATUSES:
            unknown[guess] += 1
        confusion[truth][guess] += 1
        correct += guess == truth
        if pr and pr.get("due_date"):
            due_n += 1
            due_hits += str(pr["due_date"])[:10] == lab["next_action"]["due_date"]

    n = len(labels)
    print(f"Labels: {labels_path.name} ({n} threads)")
    print(f"Predictions matched: {n - missing}/{n}" + (f"  ({missing} missing, counted wrong)" if missing else ""))
    if unknown:
        print("Unrecognised status values: " + ", ".join(f"{k!r}×{v}" for k, v in unknown.items()))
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
    cols = STATUSES + (["(missing)"] if missing else []) + sorted(k for k in unknown)
    short = {s: s[:8] for s in cols}
    print(" " * 16 + "".join(f"{short[c]:>10}" for c in cols))
    for s in STATUSES:
        if sum(confusion[s].values()):
            print(f"{s:<16}" + "".join(f"{confusion[s][c]:>10}" for c in cols))
    print()
    if due_n:
        print(f"Due dates matching the default rules: {due_hits}/{due_n} (information only)")
    print(f"Macro F1: {sum(f1s) / len(f1s):.3f}")
    print(f"STATUS ACCURACY: {correct}/{n} = {correct / n:.1%}")


if __name__ == "__main__":
    main()
