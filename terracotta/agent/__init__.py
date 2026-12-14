import re
from calendar import monthrange
from collections import defaultdict
from collections.abc import Sequence, Set
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from heapq import merge

from terracotta.agent.messages import (
    BOOKING_EVENT_TYPES,
    Intent,
    is_delivery_failure,
    message_text,
    read_intent,
)
from terracotta.contracts import (
    Evidence,
    NextAction,
    Rules,
    SimulatedSend,
    Status,
    ThreadAssessment,
)
from terracotta.dataset import Company, Dataset, GraphMessage, Signal


def assess(
    dataset: Dataset,
    *,
    as_of: date,
    rules: Rules,
    simulated_sends: Sequence[SimulatedSend] = (),
) -> list[ThreadAssessment]:
    crm = _CRMIndex(dataset.crm.companies)
    signals = [
        signal
        for signal in dataset.signals.signals
        if signal.type in {"funding_round", "finance_hire"} and signal.date <= as_of
    ]
    lender_domain = dataset.team.lender.domain.lower()
    thread_ids = dataset.thread_ids_by_mailbox()
    threads = _mail_threads(dataset, as_of, lender_domain)
    sends_by_thread = _simulated_threads(simulated_sends, thread_ids, as_of)

    results = []
    for key in sorted(threads, key=thread_ids.__getitem__):
        owner_id, conversation_id = key
        thread_id = thread_ids[key]
        messages = threads[key]
        messages.sort(
            key=lambda item: (
                item.message.sentDateTime,
                not item.outbound,
                item.message.id,
            )
        )
        contact, company, domain, review_reason = crm.match(
            messages, owner_id, lender_domain
        )
        state = _ThreadState()
        sends = sorted(sends_by_thread[key], key=lambda item: item.sent_at)
        mail_events: Sequence[_Message | _SimulatedMessage] = messages
        for item in merge(mail_events, sends, key=lambda item: item.sent_at):
            if isinstance(item, _SimulatedMessage):
                state.consume_simulated(item)
            else:
                state.consume(item, item.text)
        status, action = _next_action(
            state,
            as_of,
            rules,
            None if review_reason else _reactivation(state, signals, domain, company),
        )
        if review_reason:
            action = NextAction(
                action="review_match", due_date=as_of, reason=review_reason
            )
        original = ThreadAssessment(
            thread_id=thread_id,
            owner_id=owner_id,
            company_id=company.company_id if company else None,
            company_name=company.name if company else None,
            company_domain=company.domain if company else domain,
            contact_email=contact,
            status=status,
            next_action=action,
            evidence=state.evidence,
            extracted=state.intent.extracted,
            confidence="high"
            if state.intent.confident and not review_reason
            else "low",
        )
        results.append(original)
        intro_id = f"intro:{thread_id}"
        intro_sends = sorted(
            sends_by_thread.get((owner_id, f"intro:{conversation_id}"), ()),
            key=lambda item: item.sent_at,
        )
        introduction = next(
            (item.send for item in intro_sends if item.send.kind == "new_intro"), None
        )
        if introduction:
            intro_state = _ThreadState()
            for item in intro_sends:
                intro_state.consume_simulated(item)
            status, action = _next_action(intro_state, as_of, rules, None)
            results.append(
                ThreadAssessment(
                    thread_id=intro_id,
                    owner_id=original.owner_id,
                    company_id=original.company_id,
                    company_name=original.company_name,
                    company_domain=original.company_domain,
                    contact_email=introduction.to_email,
                    status=status,
                    next_action=action,
                    evidence=intro_state.evidence,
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
    outbound: bool
    text: str

    @property
    def sent_at(self) -> datetime:
        return self.message.sentDateTime


@dataclass(frozen=True)
class _SimulatedMessage:
    send: SimulatedSend
    index: int

    @property
    def sent_at(self) -> datetime:
        return self.send.sent_at


def _mail_threads(
    dataset: Dataset, as_of: date, lender_domain: str
) -> dict[tuple[str, str], list[_Message]]:
    threads: dict[tuple[str, str], list[_Message]] = defaultdict(list)
    for box in dataset.mailbox.mailboxes:
        folders = {folder.id: folder.wellKnownName for folder in box.mailFolders}
        for message in box.value:
            if message.sentDateTime.date() > as_of:
                continue
            folder = folders.get(message.parentFolderId)
            outbound = folder == "sentitems" or (
                folder is None
                and _domain(message.from_.emailAddress.address) == lender_domain
            )
            threads[box.user_id, message.conversationId].append(
                _Message(message, outbound, message_text(message))
            )
    return threads


def _simulated_threads(
    sends: Sequence[SimulatedSend], thread_ids: dict[tuple[str, str], str], as_of: date
) -> dict[tuple[str, str], list[_SimulatedMessage]]:
    keys_by_public_id = {
        (owner_id, thread_id): (owner_id, conversation_id)
        for (owner_id, conversation_id), thread_id in thread_ids.items()
    }
    threads: dict[tuple[str, str], list[_SimulatedMessage]] = defaultdict(list)
    for index, send in enumerate(sends):
        if send.sent_at.date() > as_of or (
            send.kind == "new_intro" and not send.to_email
        ):
            continue
        source_id = send.conversation_id.removeprefix("intro:")
        key = (send.owner_id, source_id)
        if key not in thread_ids:
            key = keys_by_public_id.get(key, key)
        owner_id, raw_id = key
        conversation_id = (
            f"intro:{raw_id}" if source_id != send.conversation_id else raw_id
        )
        threads[owner_id, conversation_id].append(_SimulatedMessage(send, index))
    return threads


def _domain(email: str) -> str:
    return email.lower().rpartition("@")[2]


_DELIVERY_SYSTEM_LOCAL_PARTS = {"mailer-daemon", "postmaster"}


def _external_participants(
    messages: list[_Message], lender_domain: str, known_contacts: Set[str]
) -> set[str]:
    participants = set()
    for item in messages:
        message = item.message
        if message.meetingMessageType:
            continue
        recipients = message.toRecipients if item.outbound else [message.from_]
        for recipient in recipients:
            email = recipient.emailAddress.address.strip().lower()
            local, _, domain = email.rpartition("@")
            if not local or not domain or domain == lender_domain:
                continue
            if (
                not item.outbound
                and local in _DELIVERY_SYSTEM_LOCAL_PARTS
                and email not in known_contacts
                and is_delivery_failure(message, item.text)
            ):
                continue
            participants.add(email)
    return participants


class _CRMIndex:
    def __init__(self, companies: list[Company]) -> None:
        self.by_contact: dict[str, list[Company]] = defaultdict(list)
        self.by_domain: dict[str, list[Company]] = defaultdict(list)
        for company in companies:
            if domain := company.domain.strip().lower():
                self.by_domain[domain].append(company)
            for contact in company.contacts:
                self.by_contact[contact.email.strip().lower()].append(company)

    def match(
        self, messages: list[_Message], owner_id: str, lender_domain: str
    ) -> tuple[str | None, Company | None, str | None, str | None]:
        participants = _external_participants(
            messages, lender_domain, self.by_contact.keys()
        )
        if not participants:
            return None, None, None, None

        exact = participants & self.by_contact.keys()
        by_domain = {
            email for email in participants if _domain(email) in self.by_domain
        }
        candidates = exact or by_domain or participants
        if len(candidates) != 1:
            domains = {
                company.domain.strip().lower()
                for email in candidates
                for company in self._companies_for(email)
            }
            return (
                None,
                None,
                next(iter(domains)) if len(domains) == 1 else None,
                "Multiple external contacts fit the thread; confirm the contact.",
            )

        (email,) = candidates
        companies = self._companies_for(email)
        owned = [company for company in companies if company.owner_id == owner_id]
        distinct = {
            (company.company_id, company.name, company.domain): company
            for company in owned or companies
        }
        if len(distinct) > 1:
            return (
                email,
                None,
                _domain(email),
                "Multiple CRM companies fit the contact; confirm the company.",
            )
        return email, next(iter(distinct.values()), None), _domain(email), None

    def _companies_for(self, email: str) -> list[Company]:
        return self.by_contact.get(email) or self.by_domain.get(_domain(email), [])


@dataclass
class _ThreadState:
    intent: Intent = field(default_factory=lambda: Intent("live", confident=False))
    changed_on: date = date.min
    unanswered: int = 0
    evidence: list[Evidence] = field(default_factory=list)
    calendar_booking: bool = False

    def consume_simulated(self, item: _SimulatedMessage) -> None:
        send = item.send
        if self.intent.kind not in {"booked", "declined", "bounce"}:
            self.intent = Intent("live")
            self.unanswered += 1
            self.changed_on = send.sent_at.date()
        self.evidence.append(
            Evidence(
                kind="message",
                source_id=f"simulated:{send.thread_id}:{item.index}",
                excerpt=send.body.strip()[:500] or send.subject,
            )
        )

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
