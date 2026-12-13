from datetime import date, datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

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
    conversationId: str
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


class Team(BaseModel):
    lender: Lender
    users: list[TeamMember]
    vc_firms: list[VCFirm]


class Dataset(BaseModel):
    mailbox: MailboxExport
    crm: CRMExport
    signals: SignalExport
    team: Team

    @property
    def thread_ids(self) -> set[str]:
        return {
            message.conversationId
            for box in self.mailbox.mailboxes
            for message in box.value
        }


def load_dataset(directory: Path = DATA_DIR) -> Dataset:
    return Dataset(
        mailbox=MailboxExport.model_validate_json(
            (directory / "mailbox.json").read_bytes()
        ),
        crm=CRMExport.model_validate_json((directory / "crm_export.json").read_bytes()),
        signals=SignalExport.model_validate_json(
            (directory / "signals.json").read_bytes()
        ),
        team=Team.model_validate_json((directory / "team.json").read_bytes()),
    )
