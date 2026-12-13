from collections import defaultdict
from datetime import date, datetime

from terracotta.agent import add_working_days
from terracotta.contracts import (
    Evidence,
    NextAction,
    ResponseModel,
    Rules,
    ThreadAssessment,
)


class SimulatedSend(ResponseModel):
    thread_id: str
    owner_id: str
    subject: str
    body: str
    sent_at: datetime


def apply_simulated_sends(
    assessments: list[ThreadAssessment],
    sends: tuple[SimulatedSend, ...],
    *,
    as_of: date,
    rules: Rules,
) -> tuple[ThreadAssessment, ...]:
    by_thread: dict[tuple[str, str], list[tuple[int, SimulatedSend]]] = defaultdict(
        list
    )
    for index, send in sorted(enumerate(sends), key=lambda item: item[1].sent_at):
        if send.sent_at.date() <= as_of:
            by_thread[(send.thread_id, send.owner_id)].append((index, send))

    result = []
    for thread in assessments:
        touches = by_thread.get((thread.thread_id, thread.owner_id))
        if not touches:
            result.append(thread)
            continue
        evidence = [
            Evidence(
                kind="message",
                source_id=f"simulated:{thread.thread_id}:{index}",
                excerpt=send.body.strip()[:500] or send.subject,
            )
            for index, send in touches
        ]
        updated = thread.model_copy(update={"evidence": [*thread.evidence, *evidence]})
        if thread.status not in {"meeting_booked", "declined"}:
            sent_on = touches[-1][1].sent_at.date()
            updated = updated.model_copy(
                update={
                    "status": "awaiting_reply",
                    "next_action": NextAction(
                        action="follow_up",
                        due_date=add_working_days(
                            sent_on, rules.follow_up_working_days, rules=rules
                        ),
                        reason="Follow up after the simulated outbound send.",
                    ),
                }
            )
        result.append(updated)
    return tuple(result)
