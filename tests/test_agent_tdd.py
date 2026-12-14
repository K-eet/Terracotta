from datetime import UTC, date, datetime, timedelta
from itertools import product
from random import Random

import pytest

from terracotta.agent import add_working_days, assess
from terracotta.agent.messages import read_intent
from terracotta.contracts import Rules, SimulatedSend
from terracotta.dataset import Address, Dataset, GraphTime, MessageBody, Recipient
from terracotta.drafting import draft_target
from tests.conftest import Label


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
    rules = Rules(bank_holidays=dataset.team.lender.bank_holidays)
    results = assess(dataset, as_of=dataset.team.lender.today, rules=rules)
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


def test_crm_matching_is_invariant_to_row_order(dataset: Dataset) -> None:
    as_of = dataset.team.lender.today
    shuffled = dataset.model_copy(deep=True)
    Random(42).shuffle(shuffled.crm.companies)
    expected = assess(dataset, as_of=as_of, rules=Rules())
    assert assess(shuffled, as_of=as_of, rules=Rules()) == expected
    assert {
        (item.owner_id, item.company_id)
        for item in expected
        if item.contact_email == "sebastian.mancini@nettly.com"
    } == {("U02", "C058"), ("U03", "C292")}


@pytest.mark.parametrize("status", ["declined", "awaiting_reply"])
def test_domain_only_crm_match_lowers_confidence_for_evidenced_status(
    dataset: Dataset, dev_labels: list[Label], status: str
) -> None:
    data = dataset.model_copy(deep=True)
    label = next(label for label in dev_labels if label.status == status)
    for box in data.mailbox.mailboxes:
        box.value = [
            message
            for message in box.value
            if message.conversationId == label.thread_id
        ]
    (exact,) = assess(data, as_of=data.team.lender.today, rules=Rules())
    assert exact.confidence == "high"
    company = next(
        company
        for company in data.crm.companies
        if company.company_id == exact.company_id
    )
    company.contacts.clear()
    (inferred,) = assess(data, as_of=data.team.lender.today, rules=Rules())
    assert inferred.status == exact.status == status
    assert inferred.company_id == company.company_id
    assert inferred.confidence == "low"


def test_contact_matching_uses_crm_evidence_and_reviews_ties(
    dataset: Dataset, dev_labels: list[Label]
) -> None:
    data = dataset.model_copy(deep=True)
    label = next(label for label in dev_labels if label.status == "awaiting_reply")
    box = next(box for box in data.mailbox.mailboxes if box.user_id == label.owner_id)
    outbound = next(
        message for message in box.value if message.conversationId == label.thread_id
    )
    box.value = [outbound]
    data.mailbox.mailboxes = [box]
    outsider = Recipient(
        emailAddress=Address(name="Unlisted", address="x@unknown.test")
    )
    outbound.toRecipients.insert(0, outsider)
    (matched,) = assess(data, as_of=data.team.lender.today, rules=Rules())
    assert matched.contact_email == label.contact_email
    assert matched.company_id == label.company_id

    company = next(c for c in data.crm.companies if c.company_id == label.company_id)
    duplicate = company.model_copy(update={"company_id": "duplicate"})
    data.crm.companies.append(duplicate)
    (ambiguous_company,) = assess(data, as_of=data.team.lender.today, rules=Rules())
    assert ambiguous_company.contact_email == label.contact_email
    assert ambiguous_company.company_id is None
    assert ambiguous_company.confidence == "low"
    assert ambiguous_company.next_action.action == "review_match"
    assert "confirm the company" in ambiguous_company.next_action.reason

    other = next(c for c in data.crm.companies if c.domain != company.domain)
    outsider.emailAddress.address = other.contacts[0].email
    outbound.toRecipients.reverse()
    (ambiguous_contact,) = assess(data, as_of=data.team.lender.today, rules=Rules())
    assert ambiguous_contact.status == matched.status
    assert ambiguous_contact.contact_email is None
    assert ambiguous_contact.company_id is None
    assert ambiguous_contact.company_domain is None
    assert ambiguous_contact.confidence == "low"
    assert ambiguous_contact.next_action.action == "review_match"
    assert "confirm the contact" in ambiguous_contact.next_action.reason

    outsider.emailAddress.address = next(
        contact.email
        for contact in company.contacts
        if contact.email != label.contact_email
    )
    (same_company,) = assess(data, as_of=data.team.lender.today, rules=Rules())
    assert same_company.contact_email is None
    assert same_company.company_domain == company.domain
    assert same_company.next_action.action == "review_match"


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


def test_external_delivery_failure_sender_is_not_a_contact_candidate(
    dataset: Dataset, dev_labels: list[Label]
) -> None:
    data = dataset.model_copy(deep=True)
    label = next(
        label for label in dev_labels if label.next_action.action == "fix_address"
    )
    box = next(box for box in data.mailbox.mailboxes if box.user_id == label.owner_id)
    box.value = [m for m in box.value if m.conversationId == label.thread_id]
    bounce = next(m for m in box.value if m.subject.startswith("Undeliverable:"))
    bounce.from_.emailAddress.address = "postmaster@external.test"
    data.mailbox.mailboxes = [box]
    data.crm.companies = []
    (thread,) = assess(data, as_of=data.team.lender.today, rules=Rules())
    assert thread.contact_email == label.contact_email
    assert thread.status == "bounced_ooo"
    assert thread.next_action.action == "fix_address"


@pytest.mark.parametrize(
    "reply_address", ["second@external.test", "postmaster@external.test"]
)
def test_known_reply_sender_with_delivery_wording_still_competes_for_match(
    dataset: Dataset, dev_labels: list[Label], reply_address: str
) -> None:
    data = dataset.model_copy(deep=True)
    label = next(
        label for label in dev_labels if label.next_action.action == "fix_address"
    )
    box = next(box for box in data.mailbox.mailboxes if box.user_id == label.owner_id)
    box.value = [
        message for message in box.value if message.conversationId == label.thread_id
    ]
    data.mailbox.mailboxes = [box]
    reply = next(
        message for message in box.value if message.subject.startswith("Undeliverable:")
    )
    reply.subject = "Re: Introduction"
    reply.body.content = "Our report couldn't be delivered to the board."
    reply.from_.emailAddress.address = reply_address
    company = next(
        company
        for company in data.crm.companies
        if company.company_id == label.company_id
    )
    contact = next(
        contact for contact in company.contacts if contact.email == label.contact_email
    )
    company.contacts.append(
        contact.model_copy(update={"contact_id": "second", "email": reply_address})
    )

    (thread,) = assess(data, as_of=data.team.lender.today, rules=Rules())

    assert thread.contact_email is None
    assert thread.next_action.action == "review_match"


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


def test_booked_follow_up_without_time_preserves_meeting_confidence(
    dataset: Dataset, dev_labels: list[Label]
) -> None:
    data = dataset.model_copy(deep=True)
    meetings = {
        label.thread_id for label in dev_labels if label.status == "meeting_booked"
    }
    box, event = next(
        (box, message)
        for box in data.mailbox.mailboxes
        for message in box.value
        if message.conversationId in meetings
        and message.meetingMessageType == "meetingRequest"
        and message.startDateTime is not None
    )
    data.mailbox.mailboxes = [box]
    box.value = [
        message
        for message in box.value
        if message.conversationId == event.conversationId
    ]
    as_of = data.team.lender.today
    (before,) = assess(data, as_of=as_of, rules=Rules())
    assert (before.status, before.confidence) == ("meeting_booked", "high")
    follow_up = event.model_copy(
        update={
            "id": "booking-without-time",
            "sentDateTime": max(message.sentDateTime for message in box.value)
            + timedelta(seconds=1),
            "startDateTime": None,
        }
    )
    box.value.append(follow_up)
    (after,) = assess(data, as_of=as_of, rules=Rules())
    assert (after.status, after.confidence) == ("meeting_booked", "high")
    assert after.extracted.meeting == before.extracted.meeting
    assert follow_up.id in {item.source_id for item in after.evidence}


@pytest.mark.parametrize("include_start", [True, False])
def test_structured_cancellation_preserves_historical_booking(
    dataset: Dataset, include_start: bool
) -> None:
    data = dataset.model_copy(deep=True)
    box, invite = next(
        (box, message)
        for box in data.mailbox.mailboxes
        for message in box.value
        if message.meetingMessageType == "meetingRequest"
        and message.startDateTime is not None
        and message.startDateTime.dateTime.date() > message.sentDateTime.date()
    )
    start = invite.startDateTime
    assert start is not None
    cancellation = invite.model_copy(
        update={
            "id": "cancellation",
            "meetingMessageType": "meetingCancelled",
            "sentDateTime": invite.sentDateTime + timedelta(days=1),
            "startDateTime": start if include_start else None,
        }
    )
    data.mailbox.mailboxes = [box]
    box.value = [invite]
    meeting_day = start.dateTime.date()

    (on_meeting_day,) = assess(data, as_of=meeting_day, rules=Rules())
    (after_meeting_day,) = assess(
        data, as_of=meeting_day + timedelta(days=1), rules=Rules()
    )
    assert on_meeting_day.meeting_disposition == "upcoming"
    assert after_meeting_day.meeting_disposition == "past"

    box.value.append(cancellation)
    (thread,) = assess(data, as_of=cancellation.sentDateTime.date(), rules=Rules())

    assert thread.status == "meeting_booked"
    assert thread.meeting_disposition == "cancelled"
    assert thread.next_action.action == "review_cancellation"
    assert draft_target(thread) == ("note", None)
    assert [item.source_id for item in thread.evidence] == [invite.id, cancellation.id]


@pytest.mark.parametrize("cancelled_hour", [14, 15])
def test_structured_cancellation_matches_text_confirmation_by_clock_time(
    dataset: Dataset, cancelled_hour: int
) -> None:
    data = dataset.model_copy(deep=True)
    box = data.mailbox.mailboxes[0]
    data.mailbox.mailboxes = [box]
    confirmation = box.value[0].model_copy(
        update={
            "meetingMessageType": None,
            "sentDateTime": datetime(2026, 12, 10, 10, tzinfo=UTC),
            "body": MessageBody(
                contentType="text", content="Confirmed for 14 December at 2pm."
            ),
        }
    )
    cancellation = confirmation.model_copy(
        update={
            "id": "cancellation",
            "meetingMessageType": "meetingCancelled",
            "sentDateTime": datetime(2026, 12, 11, 10, tzinfo=UTC),
            "startDateTime": GraphTime(
                dateTime=datetime(2026, 12, 14, cancelled_hour, tzinfo=UTC),
                timeZone="UTC",
            ),
        }
    )
    box.value = [confirmation]
    as_of = cancellation.sentDateTime.date()
    (before,) = assess(data, as_of=as_of, rules=Rules())
    assert before.extracted.meeting == datetime(2026, 12, 14, 14)
    assert before.meeting_disposition == "upcoming"

    box.value.append(cancellation)
    (after,) = assess(data, as_of=as_of, rules=Rules())

    assert after.status == "meeting_booked"
    if cancelled_hour == 14:
        assert after.meeting_disposition == "cancelled"
        assert after.next_action.action == "review_cancellation"
        assert after.evidence[-1].source_id == cancellation.id
    else:
        assert after.meeting_disposition == "upcoming"
        assert after.next_action.action == "update_crm_stage"


@pytest.mark.parametrize("acceptance_has_start", [True, False])
@pytest.mark.parametrize("replacement_has_start", [True, False])
def test_late_acceptance_does_not_reinstate_a_cancelled_meeting(
    dataset: Dataset, acceptance_has_start: bool, replacement_has_start: bool
) -> None:
    data = dataset.model_copy(deep=True)
    box, invite = next(
        (box, message)
        for box in data.mailbox.mailboxes
        for message in box.value
        if message.meetingMessageType == "meetingRequest"
        and message.startDateTime is not None
        and message.startDateTime.dateTime.date() > message.sentDateTime.date()
    )
    start = invite.startDateTime
    assert start is not None
    data.mailbox.mailboxes = [box]
    cancellation = invite.model_copy(
        update={
            "id": "cancellation",
            "meetingMessageType": "meetingCancelled",
            "sentDateTime": invite.sentDateTime + timedelta(minutes=1),
        }
    )
    acceptance = invite.model_copy(
        update={
            "id": "late-acceptance",
            "meetingMessageType": "meetingAccepted",
            "sentDateTime": invite.sentDateTime + timedelta(minutes=2),
            "startDateTime": start if acceptance_has_start else None,
        }
    )
    box.value = [invite, cancellation, acceptance]
    as_of = start.dateTime.date()
    (cancelled,) = assess(data, as_of=as_of, rules=Rules())

    assert cancelled.status == "meeting_booked"
    assert cancelled.meeting_disposition == "cancelled"
    assert cancelled.next_action.action == "review_cancellation"
    assert [item.source_id for item in cancelled.evidence] == [
        invite.id,
        cancellation.id,
    ]

    replacement = invite.model_copy(
        update={
            "id": "replacement-invite",
            "sentDateTime": invite.sentDateTime + timedelta(minutes=3),
            "startDateTime": start.model_copy(
                update={"dateTime": start.dateTime + timedelta(days=1)}
            )
            if replacement_has_start
            else None,
        }
    )
    box.value.append(replacement)
    (booked,) = assess(data, as_of=as_of, rules=Rules())
    if replacement_has_start:
        assert booked.meeting_disposition == "upcoming"
        assert booked.next_action.action == "update_crm_stage"
    else:
        assert booked.meeting_disposition == "unknown"
        assert booked.extracted.meeting is None
        assert booked.next_action.due_date == as_of


@pytest.mark.parametrize("second_cancellation", [False, True])
@pytest.mark.parametrize("rebooked_has_start", [True, False])
def test_late_acceptance_does_not_replace_a_new_invite(
    dataset: Dataset, second_cancellation: bool, rebooked_has_start: bool
) -> None:
    data = dataset.model_copy(deep=True)
    box = data.mailbox.mailboxes[0]
    data.mailbox.mailboxes = [box]
    sent = datetime(2026, 12, 10, 10, tzinfo=UTC)
    first_start = GraphTime(dateTime=sent + timedelta(days=1), timeZone="UTC")
    next_start = GraphTime(dateTime=sent + timedelta(days=2), timeZone="UTC")
    invite = box.value[0].model_copy(
        update={
            "meetingMessageType": "meetingRequest",
            "sentDateTime": sent,
            "startDateTime": first_start,
        }
    )
    cancelled = invite.model_copy(
        update={"id": "cancelled", "meetingMessageType": "meetingCancelled"}
    )
    replacement = invite.model_copy(
        update={"id": "replacement", "startDateTime": next_start}
    )
    late = invite.model_copy(
        update={"id": "late", "meetingMessageType": "meetingAccepted"}
    )
    replacement_cancelled = cancelled.model_copy(
        update={"id": "replacement-cancelled", "startDateTime": next_start}
    )
    messages = [invite, cancelled, replacement]
    if second_cancellation:
        messages.append(replacement_cancelled)
        next_start = GraphTime(dateTime=sent + timedelta(days=3), timeZone="UTC")
        messages.append(
            invite.model_copy(update={"id": "third", "startDateTime": next_start})
        )
    messages.append(late)
    box.value = [
        message.model_copy(update={"sentDateTime": sent + timedelta(minutes=i)})
        for i, message in enumerate(messages)
    ]
    (booked,) = assess(data, as_of=sent.date(), rules=Rules())
    assert booked.extracted.meeting == next_start.dateTime
    assert booked.meeting_disposition == "upcoming"
    assert late.id not in [item.source_id for item in booked.evidence]

    box.value.append(
        cancelled.model_copy(
            update={
                "id": "final-cancellation",
                "startDateTime": next_start,
                "sentDateTime": sent + timedelta(minutes=len(messages)),
            }
        )
    )
    (booked,) = assess(data, as_of=sent.date(), rules=Rules())
    assert booked.meeting_disposition == "cancelled"

    box.value.extend(
        [
            invite.model_copy(
                update={
                    "id": "rebooked",
                    "sentDateTime": sent + timedelta(minutes=len(messages) + 1),
                    "startDateTime": first_start if rebooked_has_start else None,
                }
            ),
            late.model_copy(
                update={
                    "id": "rebooked-acceptance",
                    "sentDateTime": sent + timedelta(minutes=len(messages) + 2),
                }
            ),
        ]
    )
    (booked,) = assess(data, as_of=sent.date(), rules=Rules())
    if rebooked_has_start:
        assert booked.extracted.meeting == first_start.dateTime
        assert booked.meeting_disposition == "upcoming"
        assert booked.evidence[-1].source_id == "rebooked-acceptance"
    else:
        assert booked.meeting_disposition == "unknown"
        assert booked.extracted.meeting is None
        assert "rebooked-acceptance" not in [item.source_id for item in booked.evidence]


@pytest.mark.parametrize(
    ("reply", "reinvite_days", "reply_after_start", "calendar_event", "disposition"),
    [
        ("Thanks, noted.", 0, False, "dated_acceptance", "cancelled"),
        ("Can we try another day?", 0, False, "dated_acceptance", None),
        ("Can we try another day?", 1, False, "dated_acceptance", None),
        (
            "I can't make it. Are you free Monday instead?",
            1,
            False,
            "dated_acceptance",
            None,
        ),
        (
            "Sorry, I can't make it. Are you free Monday instead?",
            1,
            False,
            "dated_acceptance",
            None,
        ),
        (
            "If I can't make it, I'll let you know.",
            1,
            False,
            "dated_acceptance",
            "upcoming",
        ),
        ("Could you send an agenda?", 1, False, "dated_acceptance", "upcoming"),
        ("Could you send the slides?", 1, True, "dated_acceptance", None),
        ("Could you send the slides?", 1, True, "undated_acceptance", None),
        ("Could you send an agenda?", 1, False, "cancellation", "cancelled"),
        ("Could you send an agenda?", 2, False, "cancellation", "cancelled"),
        ("Could you send an agenda?", 1, False, "undated_acceptance", "upcoming"),
    ],
)
def test_reply_after_cancellation(
    dataset: Dataset,
    reply: str,
    reinvite_days: int,
    reply_after_start: bool,
    calendar_event: str,
    disposition: str | None,
) -> None:
    data = dataset.model_copy(deep=True)
    box = data.mailbox.mailboxes[0]
    data.mailbox.mailboxes = [box]
    sent = datetime(2026, 12, 10, 10, tzinfo=UTC)
    invite = box.value[0].model_copy(
        update={
            "meetingMessageType": "meetingRequest",
            "sentDateTime": sent,
            "startDateTime": GraphTime(
                dateTime=sent + timedelta(days=1), timeZone="UTC"
            ),
        }
    )
    cancellation = invite.model_copy(
        update={
            "id": "cancellation",
            "meetingMessageType": "meetingCancelled",
            "sentDateTime": sent + timedelta(minutes=1),
        }
    )
    inbox = next(f.id for f in box.mailFolders if f.wellKnownName == "inbox")
    response = invite.model_copy(
        update={
            "id": "prospect-reply",
            "meetingMessageType": None,
            "parentFolderId": inbox,
            "subject": reply,
            "body": invite.body.model_copy(update={"content": reply}),
            "sentDateTime": sent + timedelta(minutes=2),
        }
    )
    box.value = [invite, cancellation]
    followup_start = GraphTime(
        dateTime=sent + timedelta(days=reinvite_days or 1), timeZone="UTC"
    )
    if reinvite_days:
        box.value.append(
            invite.model_copy(
                update={
                    "id": "reinvite",
                    "sentDateTime": response.sentDateTime,
                    "startDateTime": followup_start,
                }
            )
        )
        response.sentDateTime += timedelta(minutes=1)
    if reply_after_start:
        response.sentDateTime += timedelta(days=reinvite_days + 1)
    box.value.append(response)

    as_of = response.sentDateTime.date()
    (thread,) = assess(data, as_of=as_of, rules=Rules())
    if not reinvite_days and disposition == "cancelled":
        assert thread.meeting_disposition == "cancelled"
        assert thread.next_action.action == "review_cancellation"
        assert [item.source_id for item in thread.evidence] == [
            invite.id,
            cancellation.id,
        ]
    else:
        assert thread.meeting_disposition is None
        assert thread.status == "live"
        assert thread.next_action.action == "reply"
        assert thread.evidence[-1].source_id == response.id
        followup = invite.model_copy(
            update={
                "id": "calendar-followup",
                "meetingMessageType": (
                    "meetingCancelled"
                    if calendar_event == "cancellation"
                    else "meetingAccepted"
                ),
                "sentDateTime": response.sentDateTime + timedelta(minutes=1),
                "startDateTime": (
                    None if calendar_event == "undated_acceptance" else followup_start
                ),
            }
        )
        box.value.append(followup)
        (after_acceptance,) = assess(data, as_of=as_of, rules=Rules())
        if disposition is not None:
            assert after_acceptance.meeting_disposition == disposition
            assert after_acceptance.extracted.meeting == followup_start.dateTime
            assert after_acceptance.next_action.action == (
                "review_cancellation"
                if disposition == "cancelled"
                else "update_crm_stage"
            )
            assert response.id in [item.source_id for item in after_acceptance.evidence]
            assert after_acceptance.evidence[-1].source_id == followup.id
        else:
            assert after_acceptance == thread


@pytest.mark.parametrize(
    ("history", "reschedules", "time_passes", "accepts", "rep_replies", "recap"),
    list(
        product(
            (
                "no_invite",
                "invite",
                "undated_invite",
                "confirmed",
                "cancelled",
                "same_slot",
                "new_slot",
                "undated_replacement",
            ),
            (False, True),
            ("before_reply", "before_acceptance", "not_yet"),
            ("undated", "original", "different", "unrelated"),
            (False, True),
            ("",),
        )
    )
    + [
        ("outreach_only", False, time_passes, accepts, False, "")
        for time_passes, accepts in product(
            ("before_reply", "before_acceptance", "not_yet"),
            ("original", "different", "unrelated"),
        )
    ]
    + [
        (history, False, time_passes, accepts, rep_replies, recap)
        for history, time_passes, accepts, recap, rep_replies in product(
            ("no_invite", "new_slot"),
            ("not_yet", "before_acceptance"),
            ("different", "undated"),
            (
                "rep_matching",
                "rep_mismatched",
                "rep_combined",
                "prospect_mismatched",
                "prospect_combined",
            ),
            (False, True),
        )
    ]
    + [
        ("no_invite", False, "not_yet", "proposal", rep_replies, recap)
        for rep_replies, recap in product(
            (False, True),
            (
                "rep_answers_proposal",
                "rep_answers_preamble",
                "rep_answers_two_slots",
                "rep_other_slot",
                "rep_mismatched_proposal",
                "rep_confirms_with_question",
            ),
        )
    ]
    + [
        (history, False, "not_yet", accepts, True, recap)
        for (history, recap), accepts in product(
            (
                ("no_invite", "prospect_recap_question"),
                ("new_slot", "rep_reschedules"),
            ),
            ("different", "undated"),
        )
    ]
    + [
        ("invite", False, "not_yet", accepts, rep_replies, recap)
        for accepts, rep_replies, recap in product(
            ("original", "proposal"),
            (False, True),
            ("rep_reschedules", "rep_reschedules_correctly", "rep_tentative_move"),
        )
    ],
)
def test_calendar_acceptance_only_supersedes_reply_with_pending_invite(
    dataset: Dataset,
    history: str,
    reschedules: bool,
    time_passes: str,
    accepts: str,
    rep_replies: bool,
    recap: str,
) -> None:
    data = dataset.model_copy(deep=True)
    box = data.mailbox.mailboxes[0]
    data.mailbox.mailboxes = [box]
    template = box.value[0]
    inbox = next(f.id for f in box.mailFolders if f.wellKnownName == "inbox")
    sent_items = next(f.id for f in box.mailFolders if f.wellKnownName == "sentitems")
    sent = datetime(2026, 12, 10, 10, tzinfo=UTC)
    original, different, unrelated = (
        GraphTime(dateTime=sent + timedelta(days=day), timeZone="UTC")
        for day in (1, 2, 7)
    )
    box.value = []

    def calendar_event(event_type: str, start: GraphTime | None) -> None:
        box.value.append(
            template.model_copy(
                update={
                    "id": f"event-{len(box.value)}",
                    "parentFolderId": (
                        inbox if event_type == "meetingAccepted" else sent_items
                    ),
                    "sentDateTime": sent + timedelta(minutes=len(box.value)),
                    "meetingMessageType": event_type,
                    "startDateTime": start,
                }
            )
        )

    outreach_only = history == "outreach_only"
    if history != "no_invite" and not outreach_only:
        calendar_event(
            "meetingRequest", None if history == "undated_invite" else original
        )
    if history == "confirmed":
        calendar_event("meetingAccepted", original)
    if history in {"cancelled", "same_slot", "new_slot", "undated_replacement"}:
        calendar_event("meetingCancelled", original)
    if history in {"same_slot", "new_slot", "undated_replacement"}:
        calendar_event(
            "meetingRequest",
            {"same_slot": original, "new_slot": different}.get(history),
        )

    if time_passes == "before_reply":
        sent += timedelta(days=3)
    if reschedules:
        reply = "Sorry, I can't make it. Are you free Monday instead?"
    elif time_passes == "before_reply":
        reply = "Could you send the slides?"
    else:
        reply = "Could you send an agenda?"
    if recap == "prospect_combined":
        reply = "Confirmed for Tuesday 18 December at 10:00. " + reply
    if recap in {
        "rep_answers_proposal",
        "rep_answers_preamble",
        "rep_answers_two_slots",
        "rep_other_slot",
        "rep_mismatched_proposal",
        "rep_confirms_with_question",
    }:
        reply = "Are you free Friday 18 December at 10:00?"
        if recap == "rep_confirms_with_question":
            reply += " Could you send an agenda?"
        elif recap == "rep_answers_preamble":
            reply = "Thanks. " + reply
        elif recap == "rep_answers_two_slots":
            reply = "Could we do Thursday 17 December at 16:00 or Friday 18 December at 10:00?"
    box.value.append(
        template.model_copy(
            update={
                "id": "outreach" if outreach_only else "prospect-reply",
                "parentFolderId": sent_items if outreach_only else inbox,
                "sentDateTime": sent + timedelta(minutes=len(box.value)),
                "meetingMessageType": None,
                "subject": "Introduction" if outreach_only else reply,
                "body": template.body.model_copy(
                    update={
                        "content": "Would you be open to a chat?"
                        if outreach_only
                        else reply
                    }
                ),
            }
        )
    )
    if rep_replies:
        box.value.append(
            template.model_copy(
                update={
                    "id": "rep-reply",
                    "parentFolderId": sent_items,
                    "sentDateTime": sent + timedelta(minutes=len(box.value)),
                    "meetingMessageType": None,
                    "subject": "Re: Meeting",
                    "body": template.body.model_copy(
                        update={"content": "Thanks for your note."}
                    ),
                }
            )
        )
    if recap and recap != "prospect_combined":
        weekday = "Friday" if recap == "rep_matching" else "Tuesday"
        confirmation = f"Confirmed for {weekday} 18 December at 10:00."
        if recap.startswith("rep_answers_") or recap == "rep_confirms_with_question":
            confirmation = "Confirmed for Friday 18 December at 10:00."
        elif recap == "rep_other_slot":
            confirmation = "Confirmed for Saturday 19 December at 10:00."
        if recap == "rep_combined":
            confirmation += " Could you send an agenda?"
        elif recap == "prospect_recap_question":
            confirmation += " Could you send the slides?"
        elif recap.startswith("rep_reschedules"):
            move_day = "Friday" if recap == "rep_reschedules_correctly" else "Tuesday"
            confirmation = (
                f"Confirmed, I've rescheduled to {move_day} 18 December at 10:00."
            )
        elif recap == "rep_tentative_move":
            confirmation = (
                "Confirmed for Friday 18 December at 10:00. Could we move the call?"
            )
        box.value.append(
            template.model_copy(
                update={
                    "id": "written-recap",
                    "parentFolderId": sent_items if recap.startswith("rep_") else inbox,
                    "sentDateTime": sent + timedelta(minutes=len(box.value)),
                    "meetingMessageType": None,
                    "subject": "Re: Meeting",
                    "body": template.body.model_copy(update={"content": confirmation}),
                }
            )
        )

    if time_passes == "before_acceptance":
        sent += timedelta(days=3)
    (before,) = assess(data, as_of=sent.date(), rules=Rules())
    rep_books = recap.startswith("rep_answers_") or recap in {
        "rep_other_slot",
        "rep_reschedules_correctly",
    }
    if rep_books:
        assert before.meeting_disposition == "upcoming"
        assert before.extracted.meeting == datetime(
            2026, 12, 19 if recap == "rep_other_slot" else 18, 10
        )
        assert before.next_action.action == "update_crm_stage"
    else:
        assert before.next_action.action == (
            "follow_up"
            if (rep_replies or outreach_only) and recap != "prospect_recap_question"
            else "reply"
        )

    start = {
        "undated": None,
        "original": original,
        "different": different,
        "unrelated": unrelated,
        "proposal": GraphTime(
            dateTime=datetime(2026, 12, 18, 10, tzinfo=UTC), timeZone="UTC"
        ),
    }[accepts]
    calendar_event("meetingAccepted", start)
    (after,) = assess(data, as_of=sent.date(), rules=Rules())
    if recap == "rep_reschedules_correctly" and accepts == "original":
        assert after == before
        return
    if (
        outreach_only
        or rep_books
        or (recap == "rep_reschedules" and accepts == "proposal")
    ):
        assert start is not None
        assert after.status == "meeting_booked"
        assert after.extracted.meeting == start.dateTime
        assert after.next_action.action == "update_crm_stage"
        return
    pending_slot = {
        "invite": "original",
        "same_slot": "original",
        "new_slot": "different",
    }.get(history)
    accepted_start = None
    if (
        pending_slot is not None
        and not reschedules
        and recap != "rep_reschedules"
        and time_passes == "not_yet"
        and accepts in {"undated", pending_slot}
    ):
        accepted_start = different if pending_slot == "different" else original
    elif (
        history in {"undated_invite", "undated_replacement"}
        and not reschedules
        and start is not None
        and start.dateTime.date() >= sent.date()
        and not (history == "undated_replacement" and accepts == "original")
    ):
        accepted_start = start
    if accepted_start is not None:
        assert after.meeting_disposition == "upcoming"
        assert after.extracted.meeting == accepted_start.dateTime
        assert after.next_action.action == "update_crm_stage"
        assert [
            item.source_id
            for item in after.evidence[
                -(3 + rep_replies + bool(recap and recap != "prospect_combined")) :
            ]
        ] == [
            "event-0" if history in {"invite", "undated_invite"} else "event-2",
            "prospect-reply",
            *(["rep-reply"] if rep_replies else []),
            *(["written-recap"] if recap and recap != "prospect_combined" else []),
            f"event-{len(box.value) - 1}",
        ]
    else:
        assert after == before


@pytest.mark.parametrize(
    ("timeline", "action"),
    [
        (
            [
                ("inbox", "Could you send an agenda?"),
                ("sentitems", "Confirmed for Tuesday 18 December at 10:00."),
            ],
            "reply",
        ),
        (
            [
                ("inbox", "Could you send an agenda?"),
                ("sentitems", "Thanks for your note."),
                ("sentitems", "Confirmed for Friday 18 December at 10:00."),
            ],
            "follow_up",
        ),
        (
            [
                (
                    "inbox",
                    "Confirmed for Tuesday 18 December at 10:00. Could you send an agenda?",
                )
            ],
            "reply",
        ),
    ],
)
def test_written_recap_does_not_displace_agenda_request(
    dataset: Dataset, timeline: list[tuple[str, str]], action: str
) -> None:
    data = dataset.model_copy(deep=True)
    box = data.mailbox.mailboxes[0]
    data.mailbox.mailboxes = [box]
    template = box.value[0]
    folders: dict[str, str] = {f.wellKnownName: f.id for f in box.mailFolders}
    sent = datetime(2026, 12, 10, 10, tzinfo=UTC)
    box.value = [
        template.model_copy(
            update={
                "id": f"message-{index}",
                "parentFolderId": folders[folder],
                "sentDateTime": sent + timedelta(minutes=index),
                "meetingMessageType": None,
                "subject": "Re: Meeting",
                "body": template.body.model_copy(update={"content": body}),
            }
        )
        for index, (folder, body) in enumerate(timeline)
    ]
    (before,) = assess(data, as_of=sent.date(), rules=Rules())
    assert before.next_action.action == action
    assert any("send an agenda" in item.excerpt for item in before.evidence)
    box.value.append(
        template.model_copy(
            update={
                "id": "unmatched-acceptance",
                "parentFolderId": folders["inbox"],
                "sentDateTime": sent + timedelta(minutes=len(timeline)),
                "meetingMessageType": "meetingAccepted",
                "startDateTime": GraphTime(
                    dateTime=datetime(2026, 12, 18, 10, tzinfo=UTC), timeZone="UTC"
                ),
            }
        )
    )
    (after,) = assess(data, as_of=sent.date(), rules=Rules())
    assert after == before


def test_dated_acceptance_can_replace_an_undated_booking_after_cancellation(
    dataset: Dataset,
) -> None:
    data = dataset.model_copy(deep=True)
    box = data.mailbox.mailboxes[0]
    data.mailbox.mailboxes = [box]
    sent = datetime(2026, 12, 10, 10, tzinfo=UTC)
    invite = box.value[0].model_copy(
        update={
            "meetingMessageType": "meetingRequest",
            "sentDateTime": sent,
            "startDateTime": None,
        }
    )
    start = GraphTime(dateTime=datetime(2026, 12, 14, 14, tzinfo=UTC), timeZone="UTC")
    cancellation = invite.model_copy(
        update={
            "id": "cancellation",
            "meetingMessageType": "meetingCancelled",
            "sentDateTime": sent + timedelta(minutes=1),
            "startDateTime": start,
        }
    )
    acceptance = invite.model_copy(
        update={
            "id": "old-acceptance",
            "meetingMessageType": "meetingAccepted",
            "sentDateTime": sent + timedelta(minutes=2),
            "startDateTime": start,
        }
    )
    box.value = [invite, cancellation, acceptance]
    (cancelled,) = assess(data, as_of=sent.date(), rules=Rules())
    assert cancelled.meeting_disposition == "cancelled"
    assert cancelled.next_action.action == "review_cancellation"

    replacement_start = start.dateTime + timedelta(days=1)
    box.value.append(
        acceptance.model_copy(
            update={
                "id": "replacement-acceptance",
                "sentDateTime": sent + timedelta(minutes=3),
                "startDateTime": start.model_copy(
                    update={"dateTime": replacement_start}
                ),
            }
        )
    )
    (booked,) = assess(data, as_of=sent.date(), rules=Rules())
    assert booked.meeting_disposition == "upcoming"
    assert booked.extracted.meeting == replacement_start
    assert booked.next_action.action == "update_crm_stage"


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


def test_england_and_wales_working_days(dataset: Dataset) -> None:
    rules = Rules(bank_holidays=dataset.team.lender.bank_holidays)
    assert add_working_days(date(2026, 12, 24), 4, rules=rules) == date(2027, 1, 4)


@pytest.mark.parametrize(
    ("status", "action"),
    [
        ("awaiting_reply", "follow_up"),
        ("live", "reply"),
        ("not_now", "park_until"),
        ("referred", "add_contact_and_start_thread"),
        ("bounced_ooo", "retry_after_return"),
        ("bounced_ooo", "fix_address"),
        ("meeting_booked", "update_crm_stage"),
        ("declined", "close_and_suppress"),
    ],
)
def test_simulated_send_transitions_and_terminal_statuses(
    dataset: Dataset, dev_labels: list[Label], status: str, action: str
) -> None:
    label = next(label for label in dev_labels if label.next_action.action == action)
    sent_at = datetime(2026, 12, 24, 12, tzinfo=UTC)
    rules = Rules(
        follow_up_working_days=4,
        max_unanswered_touches=8,
        bank_holidays=dataset.team.lender.bank_holidays,
    )
    send = SimulatedSend(
        thread_id=label.thread_id,
        owner_id=label.owner_id,
        subject="Follow-up",
        body="Checking in.",
        sent_at=sent_at,
    )
    as_of = sent_at.date()
    before = next(
        thread
        for thread in assess(dataset, as_of=as_of, rules=rules)
        if thread.thread_id == label.thread_id
    )
    after = next(
        thread
        for thread in assess(dataset, as_of=as_of, rules=rules, simulated_sends=(send,))
        if thread.thread_id == label.thread_id
    )
    touch = after.evidence[-1]
    assert (touch.kind, touch.source_id, touch.excerpt) == (
        "message",
        f"simulated:{label.thread_id}:0",
        "Checking in.",
    )
    if status in {"meeting_booked", "declined"} or action == "fix_address":
        assert after.status == before.status == status
        assert after.next_action == before.next_action
        assert after.extracted == before.extracted
    else:
        assert after.status == "awaiting_reply"
        assert after.next_action.action == "follow_up"
        assert after.next_action.due_date == date(2027, 1, 4)


def test_simulated_sends_count_in_chronological_order(
    dataset: Dataset, dev_labels: list[Label]
) -> None:
    label = next(label for label in dev_labels if label.status == "live")
    send = SimulatedSend(
        thread_id=label.thread_id,
        owner_id=label.owner_id,
        subject="Follow-up",
        body="Checking in.",
        sent_at=datetime(2026, 12, 12, 12, tzinfo=UTC),
    )
    second = send.model_copy(update={"sent_at": send.sent_at + timedelta(hours=1)})
    third = send.model_copy(update={"sent_at": send.sent_at + timedelta(hours=2)})
    rules = Rules()
    as_of = dataset.team.lender.today
    two = next(
        thread
        for thread in assess(
            dataset, as_of=as_of, rules=rules, simulated_sends=(second, send)
        )
        if thread.thread_id == label.thread_id
    )
    assert two.next_action.action == "follow_up"
    assert two.next_action.due_date == date(2026, 12, 22)
    assert [item.source_id for item in two.evidence[-2:]] == [
        f"simulated:{label.thread_id}:1",
        f"simulated:{label.thread_id}:0",
    ]
    three = next(
        thread
        for thread in assess(
            dataset, as_of=as_of, rules=rules, simulated_sends=(second, third, send)
        )
        if thread.thread_id == label.thread_id
    )
    assert three.status == "awaiting_reply"
    assert three.next_action.action == "close_or_try_other_contact"
    assert three.next_action.due_date == as_of


def test_simulated_sends_ignore_unknown_threads_other_owners_and_future_dates(
    dataset: Dataset, dev_labels: list[Label]
) -> None:
    label = dev_labels[0]
    as_of = dataset.team.lender.today
    send = SimulatedSend(
        thread_id=label.thread_id,
        owner_id=label.owner_id,
        subject="Follow-up",
        body="Checking in.",
        sent_at=datetime(2026, 12, 13, 12, tzinfo=UTC),
    )
    assert assess(
        dataset,
        as_of=as_of,
        rules=Rules(),
        simulated_sends=(
            send.model_copy(update={"thread_id": "missing"}),
            send.model_copy(update={"owner_id": "wrong-owner"}),
            send.model_copy(update={"sent_at": send.sent_at + timedelta(days=1)}),
        ),
    ) == assess(dataset, as_of=as_of, rules=Rules())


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


@pytest.mark.parametrize(
    ("subject", "body", "status", "action", "confidence"),
    [
        (
            "Re: Introduction",
            "<p>Could you send&nbsp;a term sheet?</p>"
            "<blockquote>We're not interested. Please remove me.</blockquote>",
            "live",
            "reply",
            "high",
        ),
        (
            "Re: Introduction",
            "<p>Noted.</p><div>From: Example<br>Sent: yesterday<br>"
            "To: Test<br>Subject: Introduction</div><p>Please remove me.</p>",
            "live",
            "reply",
            "low",
        ),
        (
            "Re: Introduction",
            "Your message couldn't be delivered. The mailbox does not exist.",
            "bounced_ooo",
            "fix_address",
            "high",
        ),
        (
            "Re: Introduction",
            "I am out of the office until 4 January. Please speak to my CFO.",
            "bounced_ooo",
            "retry_after_return",
            "high",
        ),
        (
            "Re: Introduction",
            "We've parked all financing conversations until Q1. Please ping me then.",
            "not_now",
            "park_until",
            "high",
        ),
        (
            "Re: Introduction",
            "Best to talk to Jane Doe, who joined recently as CFO. Her email is jane@example.com.",
            "referred",
            "add_contact_and_start_thread",
            "high",
        ),
    ],
)
def test_reply_intent_uses_current_content(
    dataset: Dataset,
    dev_labels: list[Label],
    subject: str,
    body: str,
    status: str,
    action: str,
    confidence: str,
) -> None:
    label = next(label for label in dev_labels if label.status == "live")
    alternate = dataset.model_copy(deep=True)
    for box in alternate.mailbox.mailboxes:
        inbox = next(
            folder.id for folder in box.mailFolders if folder.wellKnownName == "inbox"
        )
        box.value = [msg for msg in box.value if msg.conversationId == label.thread_id]
        for message in box.value:
            if message.parentFolderId == inbox:
                message.subject = subject
                message.body.content = body
    (thread,) = assess(alternate, as_of=alternate.team.lender.today, rules=Rules())
    assert (thread.status, thread.next_action.action, thread.confidence) == (
        status,
        action,
        confidence,
    )
    assert all(
        "Please remove me" not in evidence.excerpt for evidence in thread.evidence
    )


def test_future_signal_cannot_reactivate_until_its_date(
    dataset: Dataset, dev_labels: list[Label]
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
    signal.date = date(2027, 1, 10)
    alternate.signals.signals = [signal]
    for as_of, expected in [
        (date(2027, 1, 9), "park_until"),
        (date(2027, 1, 10), "re_engage"),
    ]:
        result = next(
            t
            for t in assess(alternate, as_of=as_of, rules=Rules())
            if t.thread_id == label.thread_id
        )
        assert result.next_action.action == expected


def test_future_calendar_invite_is_not_evidence_yet(
    dataset: Dataset, dev_labels: list[Label]
) -> None:
    label = next(label for label in dev_labels if label.status == "live")
    alternate = dataset.model_copy(deep=True)
    box = next(b for b in alternate.mailbox.mailboxes if b.user_id == label.owner_id)
    invite = next(
        m
        for b in alternate.mailbox.mailboxes
        for m in b.value
        if m.meetingMessageType == "meetingRequest"
    ).model_copy(
        update={
            "conversationId": label.thread_id,
            "sentDateTime": datetime.fromisoformat("2026-12-14T10:00:00+00:00"),
        }
    )
    box.value.append(invite)
    for as_of, expected in [
        (invite.sentDateTime.date() - timedelta(days=1), "live"),
        (invite.sentDateTime.date(), "meeting_booked"),
    ]:
        result = next(
            t
            for t in assess(alternate, as_of=as_of, rules=Rules())
            if t.thread_id == label.thread_id
        )
        assert result.status == expected
        assert (invite.id in {e.source_id for e in result.evidence}) == (
            expected == "meeting_booked"
        )


def test_ooo_does_not_reset_unanswered_outreach(dataset: Dataset) -> None:
    thread = next(
        thread
        for thread in assess(dataset, as_of=dataset.team.lender.today, rules=Rules())
        if thread.contact_email == "ben.rossi@jaspon.co"
    )
    assert thread.next_action.action == "close_or_try_other_contact"


@pytest.mark.parametrize(
    "sent_on", [date(2026, 12, 13), date(2026, 12, 23), date(2027, 1, 2)]
)
def test_ooo_range_retries_after_the_end_of_the_absence(
    dataset: Dataset, dev_labels: list[Label], sent_on: date
) -> None:
    label = next(
        label
        for label in dev_labels
        if label.next_action.action == "retry_after_return"
    )
    alternate = dataset.model_copy(deep=True)
    message = next(
        m
        for b in alternate.mailbox.mailboxes
        for m in b.value
        if m.conversationId == label.thread_id
        and m.subject.startswith("Automatic reply:")
    )
    message.body.content = "I am out of the office from 21 December through 4 January."
    message.sentDateTime = message.sentDateTime.replace(
        year=sent_on.year, month=sent_on.month, day=sent_on.day
    )
    thread = next(
        t
        for t in assess(alternate, as_of=sent_on, rules=Rules())
        if t.thread_id == label.thread_id
    )
    assert thread.extracted.return_date == date(2027, 1, 4)
    assert thread.next_action.due_date == date(2027, 1, 5)


@pytest.mark.parametrize(
    ("body", "email"),
    [
        ("Please speak to Jane Doe (CFO). Best, Alex Smith alex@example.com", None),
        ("Contact Jane Doe at jane@example.com.", "jane@example.com"),
        ("Contact Jane Doe on jane@example.com.", "jane@example.com"),
        ("Contact Jane Doe via jane@example.com.", "jane@example.com"),
        ("Contact Jane Doe: jane@example.com.", "jane@example.com"),
    ],
)
def test_referral_email_belongs_to_named_contact(
    dataset: Dataset, body: str, email: str | None
) -> None:
    message = (
        dataset.mailbox.mailboxes[0]
        .value[0]
        .model_copy(update={"subject": "Re: Introduction", "meetingMessageType": None})
    )
    intent = read_intent(message, body, outbound=False)
    assert intent is not None and intent.extracted.referred_contact is not None
    assert intent.extracted.referred_contact.name == "Jane Doe"
    assert intent.extracted.referred_contact.email == email


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ("Confirmed for 18 December at 10:00. Could you send the agenda?", "booked"),
        ("Friday 10am is confirmed; could you send an agenda?", "booked"),
        (
            "Friday 18 December at 10:00 is confirmed; could you send an agenda?",
            "booked",
        ),
        ("Confirmed. 18 December at 10:00.", "booked"),
        ("Confirmed. Friday at 10am.", "booked"),
        ("Confirmed. Friday at 10am?", "live"),
        ("That works. Friday 18 December at 10:00.", "booked"),
        ("Confirmed. Is 18 December at 10:00 possible?", "live"),
        ("Confirmed. 18 December at 10:00?", "live"),
        ("Thursday 10am works for us; is that available?", "live"),
        ("Friday 18 December at 10:00 works for us; is that available?", "live"),
        ("Friday 18 December at 10:00 works for me; are you free then?", "live"),
        ("Friday 18 December at 10:00 works for me; does that work for you?", "live"),
        ("Would 18 December at 10:00 work for me to send an invite?", "live"),
        ("Confirmed receipt of the deck. Are you free Tuesday 3pm?", "live"),
        (
            "Confirmed receipt of the deck. I am free 18 December at 10:00. Does that work?",
            "live",
        ),
        (
            "Confirmed receipt of the deck; I am free 18 December at 10:00.",
            "live",
        ),
    ],
)
def test_confirmed_meeting_can_include_an_unrelated_question(
    dataset: Dataset, body: str, expected: str
) -> None:
    message = (
        dataset.mailbox.mailboxes[0]
        .value[0]
        .model_copy(
            update={
                "subject": "Re: Introduction",
                "meetingMessageType": None,
                "sentDateTime": datetime.fromisoformat("2026-12-13T10:00:00+00:00"),
            }
        )
    )
    intent = read_intent(message, body, outbound=False)
    assert intent is not None and intent.kind == expected
    if expected == "booked":
        assert intent.extracted.meeting == datetime(2026, 12, 18, 10)


@pytest.mark.parametrize(
    "body",
    [
        "Confirmed. Tuesday 18 December at 10:00.",
        "Confirmed for Tuesday 18 December at 10:00. Could you send the agenda?",
    ],
)
def test_mismatched_weekday_needs_owner_confirmation(
    dataset: Dataset, body: str
) -> None:
    message = (
        dataset.mailbox.mailboxes[0]
        .value[0]
        .model_copy(
            update={
                "subject": "Re: Introduction",
                "meetingMessageType": None,
                "sentDateTime": datetime.fromisoformat("2026-12-13T10:00:00+00:00"),
            }
        )
    )
    intent = read_intent(message, body, outbound=False)
    assert intent is not None
    assert intent.kind == "live" and not intent.confident
    assert intent.extracted.meeting is None


def test_next_weekday_slot_is_in_the_following_week(dataset: Dataset) -> None:
    message = (
        dataset.mailbox.mailboxes[0]
        .value[0]
        .model_copy(
            update={
                "meetingMessageType": None,
                "sentDateTime": datetime.fromisoformat("2026-12-11T08:00:00+00:00"),
            }
        )
    )
    intent = read_intent(message, "See you next Friday at 10am.", outbound=True)
    assert intent is not None and intent.kind == "booked"
    assert intent.extracted.meeting == datetime(2026, 12, 18, 10)


@pytest.mark.parametrize(
    "body, hour, minute",
    [
        ("See you Friday at 3:30 p.m.", 15, 30),
        ("See you Friday at 3:30 P.M. Does that work?", 15, 30),
        ("See you Friday at 10 A.M.; could you send an agenda?", 10, 0),
    ],
)
def test_meeting_slot_with_dotted_meridiem(
    dataset: Dataset, body: str, hour: int, minute: int
) -> None:
    message = (
        dataset.mailbox.mailboxes[0]
        .value[0]
        .model_copy(
            update={
                "meetingMessageType": None,
                "sentDateTime": datetime.fromisoformat("2026-12-13T08:00:00+00:00"),
            }
        )
    )
    intent = read_intent(message, body, outbound=True)
    assert intent is not None and intent.kind == "booked"
    assert intent.extracted.meeting == datetime(2026, 12, 18, hour, minute)


@pytest.mark.parametrize("event_type", ["meetingRequest", "meetingAccepted"])
@pytest.mark.parametrize(
    "body, calendar_last, expected",
    [
        (
            "Confirmed for Tuesday 18 December at 10:00.",
            False,
            ("meeting_booked", "high"),
        ),
        (
            "Confirmed, I've rescheduled to Tuesday 18 December at 10:00.",
            False,
            ("live", "low"),
        ),
        (
            "Confirmed, I've rescheduled to Tuesday 18 December at 10:00.",
            True,
            ("meeting_booked", "high"),
        ),
    ],
)
def test_calendar_booking_outweighs_a_mismatched_weekday_in_text(
    dataset: Dataset,
    event_type: str,
    body: str,
    calendar_last: bool,
    expected: tuple[str, str],
) -> None:
    alternate = dataset.model_copy(deep=True)
    box, event = next(
        (box, message)
        for box in alternate.mailbox.mailboxes
        for message in box.value
        if message.meetingMessageType == event_type
    )
    inbox = next(
        folder.id for folder in box.mailFolders if folder.wellKnownName == "inbox"
    )
    recap = event.model_copy(
        update={
            "id": "mismatched-recap",
            "subject": "Re: Introduction",
            "meetingMessageType": None,
            "parentFolderId": inbox,
            "sentDateTime": datetime.fromisoformat("2026-12-13T20:00:00+00:00"),
        },
        deep=True,
    )
    recap.body.content = body
    if calendar_last:
        event.sentDateTime = datetime.fromisoformat("2026-12-13T21:00:00+00:00")
    box.value.append(recap)
    thread = next(
        t
        for t in assess(alternate, as_of=alternate.team.lender.today, rules=Rules())
        if t.thread_id == event.conversationId
    )
    assert event.startDateTime is not None
    assert (thread.status, thread.confidence) == expected
    if expected[0] == "meeting_booked":
        assert thread.extracted.meeting == event.startDateTime.dateTime
        assert event.id in {evidence.source_id for evidence in thread.evidence}
    else:
        assert thread.extracted.meeting is None
        assert recap.id in {evidence.source_id for evidence in thread.evidence}
