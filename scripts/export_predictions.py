import argparse
from pathlib import Path

from terracotta.agent import assess
from terracotta.contracts import Rules, ThreadAssessment
from terracotta.dataset import DATA_DIR, load_dataset


def export_predictions(
    assessments: list[ThreadAssessment], *, json_path: Path, csv_path: Path
) -> None:
    raise NotImplementedError("TDD: eval")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data", type=Path, default=DATA_DIR)
    parser.add_argument("--json", type=Path, default=Path("predictions.json"))
    parser.add_argument("--csv", type=Path, default=Path("predictions.csv"))
    args = parser.parse_args()
    dataset = load_dataset(args.data)
    assessments = assess(dataset, as_of=dataset.team.lender.today, rules=Rules())
    export_predictions(assessments, json_path=args.json, csv_path=args.csv)


if __name__ == "__main__":
    main()
