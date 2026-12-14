from datetime import date

from fastapi.testclient import TestClient

from api.main import app
from scripts.generate_types import TARGET, render_types
from terracotta.contracts import Rules
from terracotta.dataset import Dataset


def test_generated_types_match_python_schema() -> None:
    assert TARGET.read_text() == render_types(), "Run make types"


def test_loads_real_dataset(dataset: Dataset) -> None:
    assert dataset.team.lender.today == date(2026, 12, 13)
    assert dataset.team.lender.bank_holidays == (
        date(2026, 12, 25),
        date(2026, 12, 28),
        date(2027, 1, 1),
    )
    assert len(dataset.mailbox.mailboxes) == len(dataset.team.users) == 10
    assert sum(len(mailbox.value) for mailbox in dataset.mailbox.mailboxes) == 627
    assert len(dataset.thread_ids) == 250
    assert len(dataset.crm.companies) == 300
    assert sum(len(company.contacts) for company in dataset.crm.companies) == 599
    assert len(dataset.signals.signals) == 95
    assert len(dataset.team.vc_firms) == 16


def test_rule_defaults() -> None:
    rules = Rules()
    assert (
        rules.follow_up_working_days,
        rules.max_unanswered_touches,
        rules.reply_working_days,
        rules.park_days,
        rules.suppress_months,
        rules.ooo_retry_working_days,
    ) == (7, 3, 2, 90, 12, 1)
    assert not rules.bank_holidays


def test_demo_endpoint_uses_real_dataset() -> None:
    with TestClient(app) as client:
        response = client.get("/api/demo")
    assert response.status_code == 200
    assert response.json() == {
        "source": "synthetic",
        "as_of": "2026-12-13",
        "thread_count": 250,
        "owner_count": 10,
    }
