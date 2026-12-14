from collections import defaultdict
from collections.abc import Callable
from datetime import UTC, date, datetime, time
from functools import lru_cache, partial
from html.parser import HTMLParser
from os import environ
from pathlib import Path
from re import split
from sqlite3 import Error as SQLiteError
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, HTTPException

from api.repository import (
    DraftAlreadySent,
    DraftFromFuture,
    InvalidDraftApproval,
    Repository,
    SQLiteRepository,
)
from terracotta.agent import assess
from terracotta.connectors import ConnectorError, load_dataset_from_env
from terracotta.contracts import (
    Conflict,
    DemoSummary,
    Draft,
    DraftReview,
    Owner,
    Rules,
    SimulatedSend,
    Status,
    ThreadAssessment,
    ThreadContext,
    ThreadMessage,
)
from terracotta.dataset import Dataset, DatasetLoadError, TeamMember, load_dataset
from terracotta.drafting import draft, draft_target

app = FastAPI(title="Terracotta")
DEFAULT_DB = Path(__file__).resolve().parents[1] / ".data" / "terracotta.sqlite3"


def get_repository() -> Repository:
    lender = get_dataset().team.lender
    return SQLiteRepository(
        Path(environ.get("TERRACOTTA_DB_PATH") or DEFAULT_DB),
        default_rules=Rules(bank_holidays=lender.bank_holidays),
        legacy_draft_as_of=lender.today,
    )


RepositoryDep = Annotated[Repository, Depends(get_repository)]
AssessmentSource = Callable[[Rules], list[ThreadAssessment]]


def _mailbox_source() -> Literal["synthetic", "graph", "gmail"]:
    source = (environ.get("TERRACOTTA_MAILBOX_SOURCE") or "synthetic").strip().lower()
    if source in {"", "synthetic"}:
        return "synthetic"
    if source == "graph":
        return "graph"
    if source == "gmail":
        return "gmail"
    raise HTTPException(
        status_code=503,
        detail="TERRACOTTA_MAILBOX_SOURCE must be 'synthetic', 'graph', or 'gmail'",
    )


@lru_cache(maxsize=1)
def get_dataset() -> Dataset:
    try:
        if _mailbox_source() == "synthetic":
            return load_dataset()
        return load_dataset_from_env()
    except (DatasetLoadError, ConnectorError) as error:
        raise HTTPException(status_code=503, detail=str(error)) from None


def get_as_of() -> date:
    override = environ.get("TERRACOTTA_AS_OF")
    if override is None:
        return get_dataset().team.lender.today
    try:
        return date.fromisoformat(override)
    except ValueError:
        raise HTTPException(
            status_code=503, detail="TERRACOTTA_AS_OF must be an ISO date"
        ) from None


def get_wall_time() -> datetime:
    return datetime.now(UTC)


def _simulated_sent_at(as_of: date, now: datetime) -> datetime:
    if now.date() > as_of:
        return datetime.combine(as_of, time.max, tzinfo=UTC)
    return datetime.combine(as_of, now.timetz())


AsOf = Annotated[date, Depends(get_as_of)]
WallTime = Annotated[datetime, Depends(get_wall_time)]


@lru_cache(maxsize=8)
def cached_assessments(
    rules_json: str, send_payloads: tuple[str, ...], as_of: date
) -> tuple[ThreadAssessment, ...]:
    data = get_dataset()
    rules = Rules.model_validate_json(rules_json)
    sends = tuple(
        SimulatedSend.model_validate_json(payload) for payload in send_payloads
    )
    return tuple(assess(data, as_of=as_of, rules=rules, simulated_sends=sends))


def get_assessment_source(repository: RepositoryDep, as_of: AsOf) -> AssessmentSource:
    def run_assessments(rules: Rules) -> list[ThreadAssessment]:
        sends = repository.list_simulated_sends()
        return list(
            cached_assessments(
                rules.model_dump_json(),
                tuple(send.model_dump_json() for send in sends),
                as_of,
            )
        )

    return run_assessments


AssessmentDep = Annotated[AssessmentSource, Depends(get_assessment_source)]
DraftSource = Callable[[ThreadAssessment, ThreadContext, TeamMember], Draft]


def get_draft_source() -> DraftSource:
    return draft


DraftDep = Annotated[DraftSource, Depends(get_draft_source)]


class _BodyParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "br":
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in {"div", "p"}:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        self.parts.append(data)


def _message_text(content: str, content_type: str) -> str:
    if content_type.lower() == "html":
        parser = _BodyParser()
        parser.feed(content)
        parser.close()
        content = "".join(parser.parts)
    return split(r"(?im)^\s*_{5,}\s*\n\s*From:", content, maxsplit=1)[0].strip()


def _build_context(thread: ThreadAssessment, *, as_of: date) -> ThreadContext:
    data = get_dataset()
    thread_ids = data.thread_ids_by_mailbox()
    mailbox = next(
        (box for box in data.mailbox.mailboxes if box.user_id == thread.owner_id),
        None,
    )
    messages = (
        sorted(
            (
                msg
                for msg in mailbox.value
                if thread_ids[mailbox.user_id, msg.conversationId] == thread.thread_id
                and msg.sentDateTime.date() <= as_of
            ),
            key=lambda msg: msg.sentDateTime,
        )
        if mailbox is not None
        else []
    )
    if mailbox is None or not messages:
        raise HTTPException(status_code=404, detail="Thread messages not found")
    sent_folders = {
        folder.id
        for folder in mailbox.mailFolders
        if folder.wellKnownName == "sentitems"
    }
    contact_name = None
    if thread.contact_email:
        email = thread.contact_email.casefold()
        contact_name = next(
            (
                address.name
                for msg in messages
                for recipient in (msg.from_, *msg.toRecipients, *msg.ccRecipients)
                if (address := recipient.emailAddress).address.casefold() == email
                and address.name
            ),
            None,
        )
    return ThreadContext(
        subject=messages[0].subject,
        contact_name=contact_name,
        messages=tuple(
            ThreadMessage(
                message_id=msg.id,
                direction="outbound"
                if msg.parentFolderId in sent_folders
                else "inbound",
                sent_at=msg.sentDateTime,
                body=_message_text(msg.body.content, msg.body.contentType),
            )
            for msg in messages
        ),
    )


def get_thread_context_source(
    as_of: AsOf,
) -> Callable[[ThreadAssessment], ThreadContext]:
    return partial(_build_context, as_of=as_of)


ThreadContextDep = Annotated[
    Callable[[ThreadAssessment], ThreadContext], Depends(get_thread_context_source)
]


def _find_owner(owner_id: str) -> TeamMember:
    for owner in get_dataset().team.users:
        if owner.user_id == owner_id:
            return owner
    raise HTTPException(status_code=404, detail="Owner not found")


def _find_thread(
    thread_id: str, repository: Repository, assessments: AssessmentSource
) -> ThreadAssessment:
    for thread in assessments(repository.get_rules()):
        if thread.thread_id == thread_id:
            return thread
    raise HTTPException(status_code=404, detail="Thread not found")


def _require_owner(thread: ThreadAssessment, owner_id: str) -> TeamMember:
    owner = _find_owner(owner_id)
    if thread.owner_id != owner_id:
        raise HTTPException(
            status_code=403, detail="Only the thread owner may manage drafts"
        )
    return owner


def _require_resolved_match(thread: ThreadAssessment) -> None:
    if thread.next_action.action == "review_match":
        raise HTTPException(status_code=409, detail=thread.next_action.reason)


def _stored_thread_id(thread: ThreadAssessment) -> str:
    parent_id = thread.thread_id.removeprefix("intro:")
    is_intro = parent_id != thread.thread_id
    for (owner_id, conversation_id), public_id in (
        get_dataset().thread_ids_by_mailbox().items()
    ):
        if owner_id == thread.owner_id and public_id == parent_id:
            return f"intro:{conversation_id}" if is_intro else conversation_id
    return thread.thread_id


@app.get("/api/health")
def health(as_of: AsOf, repository: RepositoryDep) -> dict[str, str]:
    try:
        repository.check_ready()
    except (SQLiteError, OSError):
        raise HTTPException(
            status_code=503, detail="TERRACOTTA_DB_PATH must be a writable SQLite file"
        ) from None
    return {"status": "ok"}


@app.get("/api/demo")
def demo_summary(as_of: AsOf) -> DemoSummary:
    data = get_dataset()
    return DemoSummary(
        source=_mailbox_source(),
        as_of=as_of,
        thread_count=len(data.thread_ids_at(as_of)),
        owner_count=len(data.team.users),
    )


@app.get("/api/owners")
def get_owners() -> list[Owner]:
    return [
        Owner(user_id=user.user_id, name=user.name, email=user.email)
        for user in get_dataset().team.users
    ]


@app.get("/api/queue/{owner_id}")
def get_queue(
    owner_id: str, repository: RepositoryDep, assessments: AssessmentDep, as_of: AsOf
) -> list[ThreadAssessment]:
    _find_owner(owner_id)
    return sorted(
        (
            thread
            for thread in assessments(repository.get_rules())
            if thread.owner_id == owner_id and thread.next_action.due_date <= as_of
        ),
        key=lambda thread: (thread.next_action.due_date, thread.thread_id),
    )


@app.get("/api/threads")
def list_threads(
    repository: RepositoryDep,
    assessments: AssessmentDep,
    owner_id: str | None = None,
    status: Status | None = None,
) -> list[ThreadAssessment]:
    if owner_id is not None:
        _find_owner(owner_id)
    return [
        thread
        for thread in assessments(repository.get_rules())
        if (owner_id is None or thread.owner_id == owner_id)
        and (status is None or thread.status == status)
    ]


@app.get("/api/threads/{thread_id}")
@app.get("/api/thread")
def get_thread(
    thread_id: str, repository: RepositoryDep, assessments: AssessmentDep
) -> ThreadAssessment:
    return _find_thread(thread_id, repository, assessments)


@app.get("/api/conflicts")
def get_conflicts(
    repository: RepositoryDep, assessments: AssessmentDep
) -> list[Conflict]:
    by_domain: dict[str, list[ThreadAssessment]] = defaultdict(list)
    for thread in assessments(repository.get_rules()):
        domain = (thread.company_domain or "").strip().lower()
        if domain:
            by_domain[domain].append(thread)

    conflicts = []
    for domain, threads in sorted(by_domain.items()):
        owners = {thread.owner_id for thread in threads}
        if len(owners) > 1:
            conflicts.append(
                Conflict(
                    company_domain=domain,
                    company_name=next(
                        (
                            thread.company_name
                            for thread in threads
                            if thread.company_name
                        ),
                        domain,
                    ),
                    owner_ids=sorted(owners),
                    thread_ids=sorted(thread.thread_id for thread in threads),
                )
            )
    return conflicts


@app.get("/api/rules")
def get_rules(repository: RepositoryDep) -> Rules:
    return repository.get_rules()


@app.put("/api/rules")
def put_rules(rules: Rules, repository: RepositoryDep) -> Rules:
    if "bank_holidays" not in rules.model_fields_set:
        rules = rules.model_copy(
            update={"bank_holidays": repository.get_rules().bank_holidays}
        )
    repository.save_rules(rules)
    return rules


@app.get("/api/threads/{thread_id}/draft")
@app.get("/api/thread/draft")
def get_draft(
    thread_id: str,
    owner_id: str,
    repository: RepositoryDep,
    assessments: AssessmentDep,
) -> Draft | None:
    thread = _find_thread(thread_id, repository, assessments)
    _require_owner(thread, owner_id)
    stored = repository.get_draft(_stored_thread_id(thread), owner_id)
    return stored.model_copy(update={"thread_id": thread_id}) if stored else None


@app.post("/api/threads/{thread_id}/draft")
@app.post("/api/thread/draft")
def create_draft(
    thread_id: str,
    owner_id: str,
    repository: RepositoryDep,
    assessments: AssessmentDep,
    draft_source: DraftDep,
    context_source: ThreadContextDep,
    as_of: AsOf,
) -> Draft:
    thread = _find_thread(thread_id, repository, assessments)
    owner = _require_owner(thread, owner_id)
    _require_resolved_match(thread)
    stored_id = _stored_thread_id(thread)
    sends = tuple(
        (index, send)
        for index, send in enumerate(repository.list_simulated_sends())
        if (send.conversation_id, send.owner_id) == (stored_id, owner_id)
        and send.sent_at.date() <= as_of
    )
    intro = next((send for _, send in sends if send.kind == "new_intro"), None)
    context = (
        ThreadContext(subject=intro.subject, messages=())
        if intro
        else context_source(thread)
    )
    touches = tuple(
        ThreadMessage(
            message_id=f"simulated:{send.thread_id}:{index}",
            direction="outbound",
            sent_at=send.sent_at,
            body=send.body,
        )
        for index, send in sends
    )
    context = context.model_copy(
        update={
            "messages": tuple(
                sorted(
                    (*context.messages, *touches), key=lambda message: message.sent_at
                )
            )
        }
    )
    pending = draft_source(thread, context, owner)
    repository.save_draft(
        pending.model_copy(update={"thread_id": stored_id}), as_of=as_of
    )
    return pending


@app.patch("/api/threads/{thread_id}/draft")
@app.patch("/api/thread/draft")
def review_draft(
    thread_id: str,
    review: DraftReview,
    repository: RepositoryDep,
    assessments: AssessmentDep,
    as_of: AsOf,
    now: WallTime,
) -> Draft:
    thread = _find_thread(thread_id, repository, assessments)
    _require_owner(thread, review.owner_id)
    if review.state == "approved":
        _require_resolved_match(thread)
    sent_at = _simulated_sent_at(as_of, now)
    expected_kind, expected_to_email = draft_target(thread)
    try:
        reviewed = repository.save_review(
            _stored_thread_id(thread),
            review,
            sent_at,
            expected_kind=expected_kind,
            expected_to_email=expected_to_email,
        )
    except DraftAlreadySent:
        raise HTTPException(status_code=409, detail="Draft already sent") from None
    except DraftFromFuture:
        raise HTTPException(
            status_code=409, detail="Draft was created after the current as-of date"
        ) from None
    except InvalidDraftApproval as error:
        raise HTTPException(status_code=422, detail=str(error)) from None
    if reviewed is None:
        raise HTTPException(status_code=404, detail="Draft not found")
    return reviewed.model_copy(update={"thread_id": thread_id})
