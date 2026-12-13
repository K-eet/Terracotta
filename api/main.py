from collections.abc import Callable
from functools import lru_cache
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
)
from terracotta.dataset import Dataset, TeamMember, load_dataset
from terracotta.drafting import draft

app = FastAPI(title="Terracotta")
local_repository: Repository = SQLiteRepository(Path(".data/terracotta.sqlite3"))


def get_repository() -> Repository:
    return local_repository


RepositoryDep = Annotated[Repository, Depends(get_repository)]
AssessmentSource = Callable[[Rules], list[ThreadAssessment]]


@lru_cache(maxsize=1)
def get_dataset() -> Dataset:
    return load_dataset()


def get_assessment_source() -> AssessmentSource:
    def run(rules: Rules) -> list[ThreadAssessment]:
        data = get_dataset()
        return assess(data, as_of=data.team.lender.today, rules=rules)

    return run


AssessmentDep = Annotated[AssessmentSource, Depends(get_assessment_source)]
DraftSource = Callable[[ThreadAssessment, TeamMember], Draft]


def get_draft_source() -> DraftSource:
    return draft


DraftDep = Annotated[DraftSource, Depends(get_draft_source)]


def not_implemented() -> HTTPException:
    return HTTPException(status_code=501, detail="TDD: backend API")


@app.get("/api/health")
def health() -> dict[str, str]:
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


@app.post("/api/threads/{thread_id}/draft")
def create_draft(
    thread_id: str,
    owner_id: str,
    repository: RepositoryDep,
    assessments: AssessmentDep,
    draft_source: DraftDep,
) -> Draft:
    raise not_implemented()


@app.patch("/api/threads/{thread_id}/draft")
def review_draft(
    thread_id: str, review: DraftReview, repository: RepositoryDep
) -> Draft:
    raise not_implemented()
