import re
from calendar import monthrange
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta

from terracotta.agent.messages import (
    BOOKING_EVENT_TYPES,
    Intent,
    message_text,
    read_intent,
)
from terracotta.contracts import Evidence, NextAction, Rules, Status, ThreadAssessment
from terracotta.dataset import Company, Dataset, GraphMessage, Signal


def assess(dataset: Dataset, *, as_of: date, rules: Rules) -> list[ThreadAssessment]:
    companies_by_contact = {
        contact.email.lower(): company
        for company in reversed(dataset.crm.companies)
        for contact in company.contacts
    }
    companies_by_domain = {
        company.domain.lower(): company for company in reversed(dataset.crm.companies)
    }
    signals = [
        signal
        for signal in dataset.signals.signals
        if signal.type in {"funding_round", "finance_hire"} and signal.date <= as_of
    ]
    lender_domain = dataset.team.lender.domain.lower()
    threads: dict[str, list[_Message]] = defaultdict(list)
    for box in dataset.mailbox.mailboxes:
        folders = {folder.id: folder.wellKnownName for folder in box.mailFolders}
        for message in box.value:
            if message.sentDateTime.date() <= as_of:
                folder = folders.get(message.parentFolderId)
                outbound = folder == "sentitems" or (
                    folder is None
                    and _domain(message.from_.emailAddress.address) == lender_domain
                )
                threads[message.conversationId].append(
                    _Message(message, box.user_id, outbound)
                )
    results = []
    for thread_id, messages in sorted(threads.items()):
        messages.sort(
            key=lambda item: (
                item.message.sentDateTime,
                not item.outbound,
                item.message.id,
            )
        )
        contact = _contact_email(messages, lender_domain)
        domain = _domain(contact) if contact else None
        company = companies_by_contact.get(contact or "") or companies_by_domain.get(
            domain or ""
        )
        state = _ThreadState()
        for item in messages:
            state.consume(item, message_text(item.message))
        status, action = _next_action(
            state, as_of, rules, _reactivation(state, signals, domain, company)
        )
        results.append(
            ThreadAssessment(
                thread_id=thread_id,
                owner_id=messages[0].owner_id,
                company_id=company.company_id if company else None,
                company_name=company.name if company else None,
                company_domain=company.domain if company else domain,
                contact_email=contact,
                status=status,
                next_action=action,
                evidence=state.evidence,
                extracted=state.intent.extracted,
                confidence="high" if state.intent.confident else "low",
            )
        )
    return results


def add_working_days(start: date, days: int, *, rules: Rules) -> date:
    direction = 1 if days >= 0 else -1
    remaining = abs(days)
    while remaining:
        start += timedelta(days=direction)
        if start.weekday() < 5 and start not in rules.bank_holidays:
            remaining -= 1
    return start


@dataclass(frozen=True)
class _Message:
    message: GraphMessage
    owner_id: str
    outbound: bool


def _domain(email: str) -> str:
    return email.lower().rpartition("@")[2]


def _contact_email(messages: list[_Message], lender_domain: str) -> str | None:
    for item in messages:
        if item.outbound:
            for recipient in item.message.toRecipients:
                email = recipient.emailAddress.address.lower()
                if "@" in email and _domain(email) != lender_domain:
                    return email
    for item in messages:
        email = item.message.from_.emailAddress.address.lower()
        if not item.outbound and "@" in email and _domain(email) != lender_domain:
            return email
    return None


@dataclass
class _ThreadState:
    intent: Intent = field(default_factory=lambda: Intent("live", confident=False))
    changed_on: date = date.min
    unanswered: int = 0
    evidence: list[Evidence] = field(default_factory=list)
    calendar_booking: bool = False

    def consume(self, item: _Message, text: str) -> None:
        message = item.message
        intent = read_intent(message, text, outbound=item.outbound)
        if intent is None:
            if not item.outbound or message.meetingMessageType:
                return
            if self.evidence and self.intent.kind in {
                "booked",
                "deferred",
                "referred",
                "declined",
            }:
                return
            self.intent = Intent("live")
            self.unanswered += 1
        else:
            if (
                self.calendar_booking
                and intent.meeting_date_conflict
                and (item.outbound or not intent.reschedules_meeting)
            ):
                return
            if intent.kind in {"bounce", "ooo"} and self.intent.kind in {
                "booked",
                "deferred",
                "referred",
                "declined",
            }:
                return
            if intent.kind != "booked":
                self.calendar_booking = False
            elif message.meetingMessageType in BOOKING_EVENT_TYPES:
                self.calendar_booking = True
            if intent.kind == "booked" and self.intent.kind == "booked":
                if intent.extracted.meeting is None:
                    intent.extracted.meeting = self.intent.extracted.meeting
            elif intent.kind != "ooo":
                self.evidence.clear()
            self.intent = intent
            if intent.kind != "ooo":
                self.unanswered = 0
        self.changed_on = message.sentDateTime.date()
        self.evidence.append(
            Evidence(
                kind="message",
                source_id=message.id,
                excerpt=text[:500] or message.subject,
            )
        )


_LEGAL_SUFFIXES = {
    "ltd",
    "limited",
    "gmbh",
    "inc",
    "plc",
    "llc",
    "sa",
    "sas",
    "ag",
    "bv",
    "ab",
}


def _company_key(name: str) -> str:
    words = re.findall(r"[^\W_]+", name.casefold())
    while len(words) > 1 and words[-1] in _LEGAL_SUFFIXES:
        words.pop()
    return " ".join(words)


def _reactivation(
    state: _ThreadState,
    signals: list[Signal],
    domain: str | None,
    company: Company | None,
) -> Signal | None:
    if state.intent.kind != "deferred":
        return None
    known_domains = {
        d.lower() for d in (domain, company.domain if company else None) if d
    }
    company_key = _company_key(company.name) if company else ""
    eligible = (
        signal
        for signal in signals
        if signal.date > state.changed_on
        and (
            signal.company_domain
            and signal.company_domain.lower() in known_domains
            or company_key
            and company_key == _company_key(signal.company_name)
        )
    )
    return max(
        eligible, key=lambda signal: (signal.date, signal.signal_id), default=None
    )


def _next_action(
    state: _ThreadState, as_of: date, rules: Rules, signal: Signal | None
) -> tuple[Status, NextAction]:
    intent = state.intent
    changed = state.changed_on
    if intent.kind == "live" and state.unanswered:
        if state.unanswered >= rules.max_unanswered_touches:
            return "awaiting_reply", NextAction(
                action="close_or_try_other_contact",
                due_date=as_of,
                reason=f"{state.unanswered} consecutive outreach messages received no reply.",
            )
        return "awaiting_reply", NextAction(
            action="follow_up",
            due_date=add_working_days(
                changed, rules.follow_up_working_days, rules=rules
            ),
            reason="The last outreach message has not received a reply.",
        )
    if intent.kind == "booked":
        return "meeting_booked", NextAction(
            action="update_crm_stage",
            due_date=as_of,
            reason="A time was agreed or a calendar invite was recorded.",
        )
    if intent.kind == "deferred":
        if signal:
            intent.extracted.reactivation_signal = signal.signal_id
            state.evidence.append(
                Evidence(
                    kind="signal", source_id=signal.signal_id, excerpt=signal.headline
                )
            )
            return "not_now", NextAction(
                action="re_engage",
                due_date=as_of,
                reason=f"New signal after the deferral: {signal.headline}",
            )
        return "not_now", NextAction(
            action="park_until",
            due_date=intent.extracted.revisit_date
            or changed + timedelta(days=rules.park_days),
            reason="The prospect asked to defer; no qualifying news has appeared since then.",
        )
    if intent.kind == "referred":
        return "referred", NextAction(
            action="add_contact_and_start_thread",
            due_date=as_of,
            reason="The prospect directed outreach to another contact.",
        )
    if intent.kind == "declined":
        year, month = divmod(
            changed.year * 12 + changed.month - 1 + rules.suppress_months, 12
        )
        due = date(year, month + 1, min(changed.day, monthrange(year, month + 1)[1]))
        return "declined", NextAction(
            action="close_and_suppress",
            due_date=due,
            reason="The prospect declined further financing outreach.",
        )
    if intent.kind == "bounce":
        return "bounced_ooo", NextAction(
            action="fix_address",
            due_date=as_of,
            reason="A delivery failure was recorded.",
        )
    if intent.kind == "ooo":
        returning = intent.extracted.return_date
        due = (
            add_working_days(returning, rules.ooo_retry_working_days, rules=rules)
            if returning
            else as_of
        )
        return "bounced_ooo", NextAction(
            action="retry_after_return",
            due_date=max(as_of, due),
            reason="An out-of-office reply gave a return date."
            if returning
            else "Check the out-of-office reply for a return date before retrying.",
        )
    return "live", NextAction(
        action="reply",
        due_date=add_working_days(changed, rules.reply_working_days, rules=rules)
        if state.evidence
        else as_of,
        reason="The prospect replied."
        if intent.confident
        else "Review the reply to confirm the prospect's intent.",
    )
