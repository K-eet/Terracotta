import json
from pathlib import Path

import pytest
from pydantic import BaseModel

from terracotta.contracts import Extracted, NextAction, Status
from terracotta.dataset import Dataset, load_dataset


class Label(BaseModel):
    thread_id: str
    owner_id: str
    company_id: str
    contact_email: str
    status: Status
    next_action: NextAction
    extracted: Extracted


@pytest.fixture(scope="session")
def dataset() -> Dataset:
    return load_dataset()


@pytest.fixture(scope="session")
def dev_labels() -> list[Label]:
    path = Path(__file__).resolve().parents[1] / "claret-outreach" / "labels_dev.json"
    return [
        Label.model_validate(label) for label in json.loads(path.read_text())["labels"]
    ]
