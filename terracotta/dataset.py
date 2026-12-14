from base64 import urlsafe_b64encode
from collections import defaultdict
from datetime import date, datetime
from pathlib import Path
from typing import Annotated, Any, Literal, TypeVar

from pydantic import BaseModel, Field, StringConstraints, ValidationError

from terracotta.contracts import Owner

DATA_DIR = Path(__file__).resolve().parents[1] / "claret-outreach"


class Address(BaseModel):
    name: str
    address: str


class Recipient(BaseModel):
    emailAddress: Address


class MessageBody(BaseModel):
    contentType: str
    content: str


class GraphTime(BaseModel):
    dateTime: datetime
    timeZone: str


class GraphMessage(BaseModel):
    id: str
    odata_type: str = Field(alias="@odata.type")
    conversationId: Annotated[str, StringConstraints(pattern=r"\S")]
    parentFolderId: str
    subject: str
    body: MessageBody
    sentDateTime: datetime
    receivedDateTime: datetime
    sender: Recipient
    from_: Recipient = Field(alias="from")
    toRecipients: list[Recipient]
    ccRecipients: list[Recipient]
    meetingMessageType: str | None = None
    startDateTime: GraphTime | None = None
    endDateTime: GraphTime | None = None


class MailFolder(BaseModel):
    id: str
    displayName: str
    wellKnownName: Literal["inbox", "sentitems"]


class Mailbox(BaseModel):
    user_id: str
    userPrincipalName: str
    displayName: str
    mailFolders: list[MailFolder]
    value: list[GraphMessage]


class MailboxExport(BaseModel):
    exported_at: datetime
    mailboxes: list[Mailbox]


class Contact(BaseModel):
    contact_id: str
    first_name: str
    last_name: str
    name: str
    title: str
    email: str
    phone: str | None
    is_primary: bool
    linkedin: str | None


class FundingRound(BaseModel):
    round: str
    amount_eur_m: float
    date: date
    lead_investor_id: str | None


class Company(BaseModel):
    company_id: str
    name: str
    domain: str
    website: str
    sector: str
    description: str
    hq_city: str
    country: str
    founded: int
    employees: int
    funding_stage: str
    total_raised_eur_m: float
    last_round: FundingRound
    investor_ids: list[str]
    owner_id: str
    crm_stage: str
    last_contact_date: date | None
    next_step: str | None
    notes: str
    created_at: date
    contacts: list[Contact]


class CRMExport(BaseModel):
    exported_at: datetime
    source: str
    companies: list[Company]


class Signal(BaseModel):
    signal_id: str
    date: date
    type: Literal[
        "funding_round", "finance_hire", "lender_facility", "headcount_change", "other"
    ]
    company_name: str
    company_domain: str | None
    headline: str
    source: str
    details: dict[str, Any]


class SignalExport(BaseModel):
    as_of: date
    signals: list[Signal]


class VCKnowledge(BaseModel):
    vc_id: str
    partner_name: str
    strength: str


class TeamMember(Owner):
    title: str
    office: str
    phone: str
    sectors: list[str]
    signature: str
    knows_vc_partners: list[VCKnowledge]


class VCPartner(BaseModel):
    name: str
    email: str
    title: str


class VCFirm(BaseModel):
    vc_id: str
    name: str
    domain: str
    hq: str
    focus_sectors: list[str]
    partners: list[VCPartner]


class Lender(BaseModel):
    name: str
    domain: str
    today: date
    bank_holidays: tuple[date, ...] = ()


class Team(BaseModel):
    lender: Lender
    users: list[TeamMember]
    vc_firms: list[VCFirm]


def _qualified_thread_id(owner_id: str, conversation_id: str) -> str:
    parts = (owner_id, conversation_id)
    return "~" + ".".join(urlsafe_b64encode(part.encode()).decode() for part in parts)


class Dataset(BaseModel):
    mailbox: MailboxExport
    crm: CRMExport
    signals: SignalExport
    team: Team

    @property
    def thread_ids(self) -> set[str]:
        return set(self.thread_ids_by_mailbox().values())

    def thread_ids_at(self, as_of: date) -> set[str]:
        ids = self.thread_ids_by_mailbox()
        return {
            ids[box.user_id, message.conversationId]
            for box in self.mailbox.mailboxes
            for message in box.value
            if message.sentDateTime.date() <= as_of
        }

    def thread_ids_by_mailbox(self) -> dict[tuple[str, str], str]:
        """Map (mailbox owner, Graph conversationId) to public IDs.

        There is no tenant or provider key. A bare ID's URL changes to the
        qualified form if another mailbox later shares that conversation ID.
        """
        owners: dict[str, set[str]] = defaultdict(set)
        for box in self.mailbox.mailboxes:
            for message in box.value:
                owners[message.conversationId].add(box.user_id)
        return {
            (owner_id, conversation_id): (
                conversation_id
                if len(owner_ids) == 1 and not conversation_id.startswith("~")
                else _qualified_thread_id(owner_id, conversation_id)
            )
            for conversation_id, owner_ids in owners.items()
            for owner_id in owner_ids
        }


class DatasetLoadError(Exception):
    pass


Export = TypeVar("Export", bound=BaseModel)


def read_export(directory: Path, filename: str, model: type[Export]) -> Export:
    try:
        return model.model_validate_json((directory / filename).read_bytes())
    except OSError:
        raise DatasetLoadError(f"Cannot read required export {filename}") from None
    except ValidationError:
        raise DatasetLoadError(f"Invalid data in required export {filename}") from None


def load_dataset(directory: Path = DATA_DIR) -> Dataset:
    return Dataset(
        mailbox=read_export(directory, "mailbox.json", MailboxExport),
        crm=read_export(directory, "crm_export.json", CRMExport),
        signals=read_export(directory, "signals.json", SignalExport),
        team=read_export(directory, "team.json", Team),
    )
