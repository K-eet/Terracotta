from datetime import date, timedelta

import pytest

from terracotta.agent import add_working_days, assess
from terracotta.contracts import Rules
from terracotta.dataset import Dataset
from tests.conftest import Label

pytestmark = pytest.mark.xfail(
    strict=True, reason="TDD: agent", raises=NotImplementedError
)


@pytest.mark.parametrize(
    ("status", "action"),
    [
        ("awaiting_reply", "follow_up"),
        ("awaiting_reply", "close_or_try_other_contact"),
        ("live", "reply"),
        ("meeting_booked", "update_crm_stage"),
        ("not_now", "park_until"),
        ("not_now", "re_engage"),
        ("referred", "add_contact_and_start_thread"),
        ("declined", "close_and_suppress"),
        ("bounced_ooo", "fix_address"),
        ("bounced_ooo", "retry_after_return"),
    ],
)
def test_real_label(
    dataset: Dataset, dev_labels: list[Label], status: str, action: str
) -> None:
    label = next(
        label
        for label in dev_labels
        if label.status == status and label.next_action.action == action
    )
    results = assess(dataset, as_of=dataset.team.lender.today, rules=Rules())
    assert len(results) == len(dataset.thread_ids) == 250
    assert {thread.thread_id for thread in results} == dataset.thread_ids
    actual = {thread.thread_id: thread for thread in results}
    thread = actual[label.thread_id]
    assert (thread.status, thread.owner_id) == (status, label.owner_id)
    assert thread.company_id == label.company_id
    assert thread.contact_email == label.contact_email
    assert thread.next_action.action == action
    assert thread.next_action.due_date == label.next_action.due_date
    assert thread.next_action.reason and thread.evidence
    for field, value in label.extracted.model_dump(exclude_none=True).items():
        assert thread.extracted.model_dump()[field] == value
    if label.extracted.reactivation_signal:
        assert any(
            item.kind == "signal"
            and item.source_id == label.extracted.reactivation_signal
            for item in thread.evidence
        )


@pytest.mark.parametrize(
    ("action", "subject", "internal"),
    [
        ("fix_address", "Undeliverable:", True),
        ("retry_after_return", "Automatic reply:", False),
    ],
)
def test_inbox_auto_messages_are_not_human_replies(
    dataset: Dataset, dev_labels: list[Label], action: str, subject: str, internal: bool
) -> None:
    label = next(label for label in dev_labels if label.next_action.action == action)
    message = next(
        msg
        for mailbox in dataset.mailbox.mailboxes
        for msg in mailbox.value
        if msg.conversationId == label.thread_id and msg.subject.startswith(subject)
    )
    assert (
        message.from_.emailAddress.address.endswith("@" + dataset.team.lender.domain)
        is internal
    )
    results = assess(dataset, as_of=dataset.team.lender.today, rules=Rules())
    thread = next(thread for thread in results if thread.thread_id == label.thread_id)
    assert thread.status == "bounced_ooo"
    assert thread.next_action.action == action
    assert message.id in {
        item.source_id for item in thread.evidence if item.kind == "message"
    }


def test_calendar_event_is_evidence_for_booked_meeting(
    dataset: Dataset, dev_labels: list[Label]
) -> None:
    meetings = {
        label.thread_id for label in dev_labels if label.status == "meeting_booked"
    }
    message = next(
        message
        for mailbox in dataset.mailbox.mailboxes
        for message in mailbox.value
        if message.conversationId in meetings
        and message.meetingMessageType == "meetingRequest"
    )
    results = assess(dataset, as_of=dataset.team.lender.today, rules=Rules())
    thread = next(
        thread for thread in results if thread.thread_id == message.conversationId
    )
    assert thread.status == "meeting_booked"
    assert thread.extracted.meeting is not None
    assert any(
        e.source_id == message.id for e in thread.evidence if e.kind == "message"
    )


@pytest.mark.parametrize(
    "ineligible", ["old", "lender_facility", "headcount_change", "other"]
)
def test_ineligible_signals_do_not_reactivate(
    dataset: Dataset, dev_labels: list[Label], ineligible: str
) -> None:
    label = next(
        label for label in dev_labels if label.next_action.action == "re_engage"
    )
    alternate = dataset.model_copy(deep=True)
    signal = next(
        s
        for s in alternate.signals.signals
        if s.signal_id == label.extracted.reactivation_signal
    )
    alternate.signals.signals = [
        signal.model_copy(
            update={"date": date(2026, 1, 1)}
            if ineligible == "old"
            else {"type": ineligible}
        )
    ]
    results = assess(alternate, as_of=alternate.team.lender.today, rules=Rules())
    thread = next(thread for thread in results if thread.thread_id == label.thread_id)
    assert thread.status == "not_now"
    assert thread.next_action.action == "park_until"
    assert thread.extracted.reactivation_signal is None


def test_england_and_wales_working_days() -> None:
    assert add_working_days(date(2026, 12, 24), 4, rules=Rules()) == date(2027, 1, 4)


def test_saved_interval_changes_the_due_date(
    dataset: Dataset, dev_labels: list[Label]
) -> None:
    label = next(
        label for label in dev_labels if label.next_action.action == "follow_up"
    )
    as_of = dataset.team.lender.today
    tighter_rules = Rules(follow_up_working_days=6)
    threads = assess(dataset, as_of=as_of, rules=tighter_rules)
    action = next(
        thread.next_action for thread in threads if thread.thread_id == label.thread_id
    )
    prior_workday = label.next_action.due_date
    while True:
        prior_workday -= timedelta(days=1)
        if (
            prior_workday.weekday() < 5
            and prior_workday not in tighter_rules.bank_holidays
        ):
            break
    assert action.action == "follow_up"
    assert action.due_date == prior_workday
