from datetime import UTC, date, datetime
from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator

Status = Literal[
    "awaiting_reply",
    "live",
    "meeting_booked",
    "not_now",
    "referred",
    "declined",
    "bounced_ooo",
]
Action = Literal[
    "follow_up",
    "close_or_try_other_contact",
    "reply",
    "update_crm_stage",
    "review_cancellation",
    "park_until",
    "re_engage",
    "add_contact_and_start_thread",
    "close_and_suppress",
    "fix_address",
    "retry_after_return",
    "review_match",
]
DraftState = Literal["pending", "approved", "dismissed"]
DraftKind = Literal["reply", "new_intro", "note"]
MeetingDisposition = Literal["upcoming", "past", "cancelled", "unknown"]


class ResponseModel(BaseModel):
    model_config = ConfigDict(json_schema_serialization_defaults_required=True)


class Rules(ResponseModel):
    follow_up_working_days: int = Field(default=7, ge=1)
    max_unanswered_touches: int = Field(default=3, ge=1)
    reply_working_days: int = Field(default=2, ge=1)
    park_days: int = Field(default=90, ge=1)
    suppress_months: int = Field(default=12, ge=1)
    ooo_retry_working_days: int = Field(default=1, ge=1)
    bank_holidays: tuple[date, ...] = ()


class NextAction(BaseModel):
    action: Action
    due_date: date
    reason: str


class Evidence(BaseModel):
    kind: Literal["message", "signal"]
    source_id: str
    excerpt: str


class ReferredContact(ResponseModel):
    name: str
    email: str | None = None
    title: str | None = None


class Extracted(ResponseModel):
    meeting: datetime | None = None
    revisit_date: date | None = None
    return_date: date | None = None
    referred_contact: ReferredContact | None = None
    reactivation_signal: str | None = None


class ThreadAssessment(ResponseModel):
    thread_id: str
    owner_id: str
    company_id: str | None = None
    company_name: str | None = None
    company_domain: str | None = None
    contact_email: str | None = None
    status: Status
    meeting_disposition: MeetingDisposition | None = None
    next_action: NextAction
    evidence: list[Evidence] = Field(default_factory=list)
    extracted: Extracted = Field(default_factory=Extracted)
    confidence: Literal["high", "low"] = "high"


class Conflict(BaseModel):
    company_domain: str
    company_name: str
    owner_ids: list[str]
    thread_ids: list[str]


class Owner(BaseModel):
    user_id: str
    name: str
    email: str


class DemoSummary(BaseModel):
    source: Literal["synthetic", "graph", "gmail", "sample"]
    as_of: date
    thread_count: int
    owner_count: int


class Draft(ResponseModel):
    thread_id: str
    owner_id: str
    subject: str
    body: str
    state: DraftState = "pending"
    kind: DraftKind = "reply"
    to_email: str | None = None


class DraftReview(BaseModel):
    owner_id: str
    state: DraftState
    body: str | None = None

    @field_validator("body")
    @classmethod
    def reject_blank_body(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
            raise ValueError("Draft body must not be blank")
        return value


class SimulatedSend(ResponseModel):
    thread_id: str
    owner_id: str
    subject: str
    body: str
    sent_at: AwareDatetime
    kind: Literal["reply", "new_intro"] = "reply"
    to_email: str | None = None

    @property
    def conversation_id(self) -> str:
        return f"intro:{self.thread_id}" if self.kind == "new_intro" else self.thread_id

    @field_validator("sent_at")
    @classmethod
    def normalize_utc(cls, value: datetime) -> datetime:
        return value.astimezone(UTC)


class ThreadMessage(BaseModel):
    message_id: str
    direction: Literal["inbound", "outbound"]
    sent_at: datetime
    body: str


class ThreadContext(BaseModel):
    subject: str
    contact_name: str | None = None
    messages: tuple[ThreadMessage, ...]
