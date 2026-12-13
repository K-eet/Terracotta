from typing import Protocol

from terracotta.contracts import Draft, ThreadAssessment
from terracotta.dataset import TeamMember


class DraftProvider(Protocol):
    def complete(self, *, prompt: str) -> str: ...


class FakeDraftProvider:
    def complete(self, *, prompt: str) -> str:
        return "Offline preview: following up on our earlier conversation."


def draft(
    thread: ThreadAssessment,
    owner: TeamMember,
    *,
    provider: DraftProvider = FakeDraftProvider(),
) -> Draft:
    raise NotImplementedError("TDD: drafting")
