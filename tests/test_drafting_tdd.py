from datetime import UTC, datetime

import pytest

from terracotta.contracts import (
    Evidence,
    ThreadAssessment,
    ThreadContext,
    ThreadMessage,
)
from terracotta.dataset import Dataset
from terracotta.drafting import draft
from tests.conftest import Label

pytestmark = pytest.mark.xfail(
    strict=True, reason="TDD: drafting", raises=NotImplementedError
)


class RecordingProvider:
    prompt = ""

    def complete(self, *, prompt: str) -> str:
        self.prompt = prompt
        return "Thanks for getting back to me."


def test_draft_passes_grounded_context_and_owner_signature(
    dataset: Dataset, dev_labels: list[Label]
) -> None:
    label = next(
        label for label in dev_labels if label.next_action.action == "re_engage"
    )
    owner = next(user for user in dataset.team.users if user.user_id == label.owner_id)
    signal = next(
        s
        for s in dataset.signals.signals
        if s.signal_id == label.extracted.reactivation_signal
    )
    thread = ThreadAssessment(
        thread_id=label.thread_id,
        owner_id=owner.user_id,
        contact_email=label.contact_email,
        status=label.status,
        next_action=label.next_action,
        extracted=label.extracted,
        evidence=[
            Evidence(kind="signal", source_id=signal.signal_id, excerpt=signal.headline)
        ],
    )
    provider = RecordingProvider()
    earlier_message = "Could we revisit once our European expansion is funded?"
    context = ThreadContext(
        subject="Funding for European expansion",
        contact_name="Taylor",
        messages=(
            ThreadMessage(
                message_id="msg-1",
                direction="inbound",
                sent_at=datetime(2026, 11, 1, tzinfo=UTC),
                body=earlier_message,
            ),
        ),
    )
    result = draft(thread, context, owner, provider=provider)
    assert signal.headline in provider.prompt
    assert owner.signature in provider.prompt
    assert earlier_message in provider.prompt
    assert context.contact_name is not None and context.contact_name in provider.prompt
    assert result.owner_id == owner.user_id and result.thread_id == thread.thread_id
    assert result.subject == f"Re: {context.subject}"
    assert result.state == "pending"
    assert "Thanks for getting back to me." in result.body
    offline = draft(thread, context, owner)
    other = next(user for user in dataset.team.users if user.user_id != owner.user_id)
    alternate = draft(
        thread.model_copy(update={"owner_id": other.user_id}), context, other
    )
    assert offline == draft(thread, context, owner)
    assert owner.signature in offline.body
    assert other.signature in alternate.body
    assert offline.body != alternate.body
