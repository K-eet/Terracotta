import argparse
import csv
import json
from datetime import date
from pathlib import Path

from terracotta.agent import assess
from terracotta.contracts import Rules, ThreadAssessment
from terracotta.dataset import DATA_DIR, load_dataset


def export_predictions(
    assessments: list[ThreadAssessment], *, json_path: Path, csv_path: Path
) -> None:
    predictions: dict[str, dict[str, str]] = {}
    for item in sorted(assessments, key=lambda assessment: assessment.thread_id):
        if item.thread_id in predictions:
            raise ValueError(f"duplicate thread_id: {item.thread_id}")
        predictions[item.thread_id] = {
            "status": item.status,
            "due_date": item.next_action.due_date.isoformat(),
            "action": item.next_action.action,
        }

    json_path.parent.mkdir(parents=True, exist_ok=True)
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.write_text(json.dumps(predictions, indent=2) + "\n", encoding="utf-8")
    with csv_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(
            handle, fieldnames=["thread_id", "status", "due_date", "action"]
        )
        writer.writeheader()
        writer.writerows(
            {"thread_id": thread_id, **prediction}
            for thread_id, prediction in predictions.items()
        )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data", type=Path, default=DATA_DIR)
    parser.add_argument("--as-of", type=date.fromisoformat)
    parser.add_argument("--bank-holidays", type=date.fromisoformat, nargs="*")
    parser.add_argument("--json", type=Path, default=Path("predictions.json"))
    parser.add_argument("--csv", type=Path, default=Path("predictions.csv"))
    args = parser.parse_args()
    dataset = load_dataset(args.data)
    lender = dataset.team.lender
    as_of = args.as_of or lender.today
    holidays = (
        lender.bank_holidays if args.bank_holidays is None else args.bank_holidays
    )
    assessments = assess(dataset, as_of=as_of, rules=Rules(bank_holidays=holidays))
    expected_ids = dataset.thread_ids_at(as_of)
    assessed_ids = {item.thread_id for item in assessments}
    if assessed_ids != expected_ids:
        raise ValueError(
            f"Assessment thread IDs do not match dataset: "
            f"missing={sorted(expected_ids - assessed_ids)}, "
            f"unexpected={sorted(assessed_ids - expected_ids)}"
        )
    export_predictions(assessments, json_path=args.json, csv_path=args.csv)


if __name__ == "__main__":
    main()
