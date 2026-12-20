"""Replay the checked-in synthetic mailbox against main at every message prefix.

To regenerate the baseline, check out the recorded main SHA in a separate
worktree, then run from that worktree with the PR's Python environment:

    PYTHONPATH="$PWD" /path/to/pr/.venv/bin/python /path/to/pr/tests/test_agent_prefixes.py \
        > /path/to/pr/tests/agent-prefixes-main.jsonl

Rows are thread ID, prefix length, then status, disposition, meeting time,
action, and a fingerprint of the ordered evidence (including excerpt text).
The reschedule timelines supplement the mailbox, where these cases are absent.
"""

import json
from collections import defaultdict
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from itertools import product
from pathlib import Path
from typing import NamedTuple

from terracotta.agent import assess
from terracotta.contracts import Rules
from terracotta.dataset import Dataset, GraphMessage, GraphTime, Mailbox, load_dataset

BASELINE = Path(__file__).with_name("agent-prefixes-main.jsonl")
EXCEPTIONS = Path(__file__).with_name("agent-prefixes-exceptions.json")
MAIN_SHA = "3b372ed45655443f6e78f37aa3807a12f4af1f3a"


class Timeline(NamedTuple):
    key: str
    box: Mailbox
    messages: list[GraphMessage]


Event = tuple[str, str, str | None, GraphTime | None]


def _timelines(dataset: Dataset) -> Iterator[Timeline]:
    ids = dataset.thread_ids_by_mailbox()
    for box in dataset.mailbox.mailboxes:
        folders = {folder.id: folder.wellKnownName for folder in box.mailFolders}
        conversations: dict[str, list[GraphMessage]] = defaultdict(list)
        for message in box.value:
            conversations[message.conversationId].append(message)
        for conversation, messages in sorted(conversations.items()):
            messages.sort(
                key=lambda msg: (
                    msg.sentDateTime,
                    folders[msg.parentFolderId] != "sentitems",
                    msg.id,
                )
            )
            yield Timeline(ids[box.user_id, conversation], box, messages)


def _reschedule_timelines(dataset: Dataset) -> Iterator[Timeline]:
    box = dataset.mailbox.mailboxes[0]
    template = box.value[0]
    folders: dict[str, str] = {
        folder.wellKnownName: folder.id for folder in box.mailFolders
    }
    sent = datetime(2026, 12, 10, 10, tzinfo=UTC)
    old, new = (
        GraphTime(dateTime=datetime(2026, 12, day, 10, tzinfo=UTC), timeZone="UTC")
        for day in (12, 18)
    )
    invite = ("sentitems", "Invite", "meetingRequest", old)
    timelines: dict[str, list[Event]] = {}
    for key, reply, confirmation, accepted in (
        (
            "reschedule-accept-old",
            "Could you send an agenda?",
            "Confirmed, I've rescheduled to Friday 18 December at 10:00.",
            old,
        ),
        (
            "reschedule-accept-new",
            "Could you send an agenda?",
            "Confirmed, I've rescheduled to Friday 18 December at 10:00.",
            new,
        ),
        (
            "reschedule-prospect-question",
            "Can we move the meeting?",
            "Confirmed for Friday 18 December at 10:00.",
            old,
        ),
    ):
        timelines[key] = [
            invite,
            ("inbox", reply, None, None),
            ("sentitems", confirmation, None, None),
            ("inbox", "Accepted", "meetingAccepted", accepted),
        ]
    timelines["reschedule-prospect-conflicting-recap"] = [
        invite,
        (
            "inbox",
            "Confirmed for Tuesday 12 December at 10:00. Can we reschedule?",
            None,
            None,
        ),
    ]
    for wording, weekday, agenda, (slot, accepted) in product(
        ("move", "confirmed-move", "recap"),
        ("Friday", "Tuesday"),
        (False, True),
        (("old", old), ("new", new)),
    ):
        prefix = {
            "move": "I've rescheduled to",
            "confirmed-move": "Confirmed, I've rescheduled to",
            "recap": "Confirmed for",
        }[wording]
        events: list[Event] = [invite]
        if agenda:
            events.append(("inbox", "Could you send an agenda?", None, None))
        events += [
            ("sentitems", f"{prefix} {weekday} 18 December at 10:00.", None, None),
            ("inbox", "Accepted", "meetingAccepted", accepted),
        ]
        timelines[f"reschedule-{wording}-{weekday}-{agenda}-{slot}"] = events
    for (name, reply), weekday in product(
        (
            (
                "deadline-date",
                "Could you send the agenda by Friday 18 December at 10:00?",
            ),
            ("deadline-weekday", "Could you share the agenda before Thursday at 10am?"),
            (
                "deadline-preamble",
                "Thanks. Would you send the agenda by 18 December at 10:00?",
            ),
            (
                "deadline-availability",
                "Is the agenda available by Friday 18 December at 10:00?",
            ),
            (
                "deadline-availability-to-send",
                "Are you available to send the agenda by Friday 18 December at 10:00?",
            ),
        ),
        ("Friday", "Tuesday"),
    ):
        timelines[f"reschedule-{name}-{weekday}"] = [
            ("inbox", reply, None, None),
            ("sentitems", f"Confirmed for {weekday} 18 December at 10:00.", None, None),
            ("inbox", "Accepted", "meetingAccepted", old),
        ]
    for name, reply in (
        ("preamble", "Thanks. Are you available Friday 18 December at 10:00?"),
        ("availability", "Would you be available Friday 18 December at 10:00?"),
        (
            "two-offers",
            "Could we do Thursday 17 December at 10:00 or Friday 18 December at 10:00?",
        ),
    ):
        timelines[f"reschedule-{name}"] = [
            ("inbox", reply, None, None),
            ("sentitems", "Confirmed for Friday 18 December at 10:00.", None, None),
            ("inbox", "Accepted", "meetingAccepted", new),
        ]
    for weekday in ("Friday", "Tuesday"):
        timelines[f"reschedule-agenda-recap-{weekday}"] = [
            ("inbox", "Could you send an agenda?", None, None),
            ("sentitems", f"Confirmed for {weekday} 18 December at 10:00.", None, None),
            ("inbox", "Accepted", "meetingAccepted", new),
        ]
        timelines[f"reschedule-move-undated-{weekday}"] = [
            invite,
            (
                "sentitems",
                f"Confirmed, I've rescheduled to {weekday} 18 December at 10:00.",
                None,
                None,
            ),
            ("inbox", "Accepted", "meetingAccepted", None),
        ]
    for key, events in timelines.items():
        yield Timeline(
            key,
            box,
            [
                template.model_copy(
                    update={
                        "id": f"{key}-{step}",
                        "conversationId": key,
                        "parentFolderId": folders[folder],
                        "subject": text,
                        "body": template.body.model_copy(update={"content": text}),
                        "sentDateTime": sent + timedelta(minutes=step),
                        "meetingMessageType": event,
                        "startDateTime": start,
                    }
                )
                for step, (folder, text, event, start) in enumerate(events)
            ],
        )


def _observations(dataset: Dataset) -> Iterator[tuple[str, int, list[str | None]]]:
    for key, box, messages in (*_timelines(dataset), *_reschedule_timelines(dataset)):
        for step, message in enumerate(messages, 1):
            as_of = message.sentDateTime.date()
            prefix = dataset.model_copy(
                update={
                    "mailbox": dataset.mailbox.model_copy(
                        update={
                            "mailboxes": [
                                box.model_copy(update={"value": messages[:step]})
                            ]
                        }
                    )
                }
            )
            (result,) = assess(prefix, as_of=as_of, rules=Rules())
            meeting = result.extracted.meeting
            disposition = result.model_dump().get("meeting_disposition")
            # Main has no disposition field. Project its booked assessments
            # onto the same date-based categories; other statuses have none.
            if (
                "meeting_disposition" not in type(result).model_fields
                and result.status == "meeting_booked"
            ):
                disposition = (
                    "unknown"
                    if meeting is None
                    else "past"
                    if meeting.date() < as_of
                    else "upcoming"
                )
            evidence = json.dumps(
                [item.model_dump(mode="json") for item in result.evidence],
                sort_keys=True,
            )
            yield (
                key,
                step,
                [
                    result.status,
                    disposition,
                    meeting.isoformat() if meeting is not None else None,
                    result.next_action.action,
                    sha256(evidence.encode()).hexdigest()[:16],
                ],
            )


def test_synthetic_thread_prefixes_match_main(dataset: Dataset) -> None:
    lines = BASELINE.read_text().splitlines()
    assert lines[0] == MAIN_SHA
    expected = {(key, step): row for key, step, row in map(json.loads, lines[1:])}
    actual = {(key, step): row for key, step, row in _observations(dataset)}
    assert len({key for key, _ in actual if not key.startswith("reschedule-")}) == 250
    assert actual.keys() == expected.keys()
    for reason, exceptions in json.loads(EXCEPTIONS.read_text()).items():
        assert reason
        for key, step, row in exceptions:
            assert key.startswith("reschedule-")
            assert expected[key, step] != row
            expected[key, step] = row
    differences = {
        key: (expected[key], row) for key, row in actual.items() if row != expected[key]
    }
    assert not differences, json.dumps(
        [
            [key, step, main, current]
            for (key, step), (main, current) in differences.items()
        ],
        indent=2,
    )


if __name__ == "__main__":
    print(MAIN_SHA)
    for observation in _observations(load_dataset()):
        print(json.dumps(observation, separators=(",", ":")))
