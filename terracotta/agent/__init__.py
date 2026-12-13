from datetime import date

from terracotta.contracts import Rules, ThreadAssessment
from terracotta.dataset import Dataset


def assess(dataset: Dataset, *, as_of: date, rules: Rules) -> list[ThreadAssessment]:
    raise NotImplementedError("TDD: agent")


def add_working_days(start: date, days: int, *, rules: Rules) -> date:
    raise NotImplementedError("TDD: agent")
