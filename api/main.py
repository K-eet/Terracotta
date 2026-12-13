from collections.abc import Callable
from functools import lru_cache
from os import environ
from pathlib import Path
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException

from api.repository import Repository, SQLiteRepository
from terracotta.agent import assess
from terracotta.contracts import (
    Conflict,
    DemoSummary,
    Draft,
    DraftReview,
    Owner,
    Rules,
    Status,
    ThreadAssessment,
    ThreadContext,
)
from terracotta.dataset import Dataset, DatasetLoadError, TeamMember, load_dataset
from terracotta.drafting import draft

app = FastAPI(title="Terracotta")
DEFAULT_DB = Path(__file__).resolve().parents[1] / ".data" / "terracotta.sqlite3"


def get_repository() -> Repository:
    return SQLiteRepository(Path(environ.get("TERRACOTTA_DB_PATH") or DEFAULT_DB))


RepositoryDep = Annotated[Repository, Depends(get_repository)]
AssessmentSource = Callable[[Rules], list[ThreadAssessment]]


@lru_cache(maxsize=1)
def get_dataset() -> Dataset:
    try:
        return load_dataset()
    except DatasetLoadError as error:
        raise HTTPException(status_code=503, detail=str(error)) from None


@lru_cache(maxsize=8)
def cached_assessments(rules_json: str) -> tuple[ThreadAssessment, ...]:
    data = get_dataset()
    rules = Rules.model_validate_json(rules_json)
    return tuple(assess(data, as_of=data.team.lender.today, rules=rules))


def run_assessments(rules: Rules) -> list[ThreadAssessment]:
    return list(cached_assessments(rules.model_dump_json()))


def get_assessment_source() -> AssessmentSource:
    return run_assessments


AssessmentDep = Annotated[AssessmentSource, Depends(get_assessment_source)]
DraftSource = Callable[[ThreadAssessment, ThreadContext, TeamMember], Draft]


def get_draft_source() -> DraftSource:
    return draft


DraftDep = Annotated[DraftSource, Depends(get_draft_source)]


def get_thread_context_source() -> Callable[[ThreadAssessment], ThreadContext]:
    def build_context(thread: ThreadAssessment) -> ThreadContext:
        raise NotImplementedError("TDD: backend API")

    return build_context


ThreadContextDep = Annotated[
    Callable[[ThreadAssessment], ThreadContext], Depends(get_thread_context_source)
]


def not_implemented() -> HTTPException:
    return HTTPException(status_code=501, detail="TDD: backend API")


@app.get("/api/health")
def health() -> dict[str, str]:
    get_dataset()
    return {"status": "ok"}


@app.get("/api/demo")
def demo_summary() -> DemoSummary:
    data = get_dataset()
    return DemoSummary(
        as_of=data.team.lender.today,
        thread_count=len(data.thread_ids),
        owner_count=len(data.team.users),
    )


@app.get("/api/owners")
def get_owners() -> list[Owner]:
    raise not_implemented()


@app.get("/api/queue/{owner_id}")
def get_queue(
    owner_id: str, repository: RepositoryDep, assessments: AssessmentDep
) -> list[ThreadAssessment]:
    raise not_implemented()


@app.get("/api/threads")
def list_threads(
    repository: RepositoryDep,
    assessments: AssessmentDep,
    owner_id: str | None = None,
    status: Status | None = None,
) -> list[ThreadAssessment]:
    raise not_implemented()


@app.get("/api/threads/{thread_id}")
def get_thread(
    thread_id: str, repository: RepositoryDep, assessments: AssessmentDep
) -> ThreadAssessment:
    raise not_implemented()


@app.get("/api/conflicts")
def get_conflicts(
    repository: RepositoryDep, assessments: AssessmentDep
) -> list[Conflict]:
    raise not_implemented()


@app.get("/api/rules")
def get_rules(repository: RepositoryDep) -> Rules:
    raise not_implemented()


@app.put("/api/rules")
def put_rules(rules: Rules, repository: RepositoryDep) -> Rules:
    raise not_implemented()


@app.get("/api/threads/{thread_id}/draft")
def get_draft(
    thread_id: str,
    owner_id: str,
    repository: RepositoryDep,
    assessments: AssessmentDep,
) -> Draft | None:
    raise not_implemented()


@app.post("/api/threads/{thread_id}/draft")
def create_draft(
    thread_id: str,
    owner_id: str,
    repository: RepositoryDep,
    assessments: AssessmentDep,
    draft_source: DraftDep,
    context_source: ThreadContextDep,
) -> Draft:
    raise not_implemented()


@app.patch("/api/threads/{thread_id}/draft")
def review_draft(
    thread_id: str, review: DraftReview, repository: RepositoryDep
) -> Draft:
    raise not_implemented()
