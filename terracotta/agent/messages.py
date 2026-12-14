import re
from calendar import day_name, month_name
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from html.parser import HTMLParser
from typing import Literal

from terracotta.contracts import Extracted, ReferredContact
from terracotta.dataset import GraphMessage

_BLOCK_TAGS = {"br", "div", "hr", "li", "p", "tr"}
_SKIP_CONTENT = {"blockquote", "head", "script", "style"}
_QUOTE_START = re.compile(
    r"^\s*(?:_{5,}\s*$|-{2,}\s*(?:original|forwarded) message\s*-{2,}"
    r"|From:[^\n]*\n\s*(?:Sent|Date):[^\n]*\n\s*To:"
    r"|On [^\n]+ wrote:\s*$|>)",
    re.IGNORECASE | re.MULTILINE,
)


class _MessageHTML(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self.hidden: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _SKIP_CONTENT:
            self.hidden.append(tag)
        elif not self.hidden and tag in _BLOCK_TAGS:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if self.hidden:
            if tag == self.hidden[-1]:
                self.hidden.pop()
        elif tag in _BLOCK_TAGS:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self.hidden:
            self.parts.append(data)


def message_text(message: GraphMessage) -> str:
    text = message.body.content
    if message.body.contentType.lower() == "html":
        parser = _MessageHTML()
        parser.feed(text)
        parser.close()
        text = "".join(parser.parts)
    quote = _QUOTE_START.search(text)
    return " ".join(text[: quote.start() if quote else len(text)].split())


_MONTHS = {name.lower(): index for index, name in enumerate(month_name) if name}
_MONTH_PATTERN = "|".join(_MONTHS)
_WEEKDAYS = {name.casefold(): index for index, name in enumerate(day_name)}
_WEEKDAY_PATTERN = "|".join(_WEEKDAYS)
_DATE_WEEKDAY = re.compile(rf"\b({_WEEKDAY_PATTERN})\s+$", re.IGNORECASE)
_DATE = re.compile(
    rf"\b(?:(?P<iso>\d{{4}}-\d{{2}}-\d{{2}})"
    rf"|(?P<uk>\d{{1,2}}/\d{{1,2}}/\d{{4}})"
    rf"|(?P<day>\d{{1,2}})(?:st|nd|rd|th)? (?P<month>{_MONTH_PATTERN})"
    rf"(?: (?P<year>\d{{4}}))?)\b",
    re.IGNORECASE,
)
_REVISIT = re.compile(
    rf"\b(?:in|until|around|probably|on) (?:(?:early|late) )?"
    rf"(?:(?P<month>{_MONTH_PATTERN})|Q(?P<quarter>[1-4]))"
    rf"(?: (?P<year>\d{{4}}))?\b",
    re.IGNORECASE,
)
_MERIDIEM = r"(?:[ap]m|[ap]\.m)\b"
_TIME = re.compile(
    r"\s*(?:,|at)?\s*(?P<hour>\d{1,2})"
    rf"(?::(?P<minute>\d{{2}})\b|(?=\s*{_MERIDIEM}))"
    rf"(?:\s*(?P<meridiem>{_MERIDIEM})\.?)?",
    re.IGNORECASE,
)
_WEEKDAY_SLOT = re.compile(
    rf"\b(?:(?P<next_week>next)\s+)?(?P<weekday>{_WEEKDAY_PATTERN}){_TIME.pattern}",
    re.IGNORECASE,
)


def _forward_date(reference: date, month: int, day: int, year: str | None) -> date:
    if year:
        return date(int(year), month, day)
    return date(
        reference.year + ((month, day) < (reference.month, reference.day)), month, day
    )


def _parse_date(match: re.Match[str], reference: date) -> date | None:
    try:
        if match["iso"]:
            return date.fromisoformat(match["iso"])
        if match["uk"]:
            day, month, year = map(int, match["uk"].split("/"))
            return date(year, month, day)
        return _forward_date(
            reference, _MONTHS[match["month"].lower()], int(match["day"]), match["year"]
        )
    except ValueError:
        return None


def _revisit_date(text: str, reference: date) -> date | None:
    explicit = _DATE.search(text)
    if explicit:
        return _parse_date(explicit, reference)
    match = _REVISIT.search(text)
    if not match:
        return None
    month = (
        _MONTHS[match["month"].lower()]
        if match["month"]
        else 3 * int(match["quarter"]) - 2
    )
    return _forward_date(reference, month, 1, match["year"])


def _parse_clock(match: re.Match[str]) -> time | None:
    hour = int(match["hour"])
    minute = int(match["minute"] or 0)
    if meridiem := match["meridiem"]:
        if not 1 <= hour <= 12:
            return None
        hour = hour % 12 + (12 if meridiem[0].lower() == "p" else 0)
    return time(hour, minute) if hour < 24 and minute < 60 else None


def _meeting_time(text: str, reference: date) -> tuple[datetime, bool] | None:
    for match in _DATE.finditer(text):
        clock = _TIME.match(text, match.end())
        day = _parse_date(match, reference)
        if day and clock and (start := _parse_clock(clock)) is not None:
            weekday = _DATE_WEEKDAY.search(text, 0, match.start())
            consistent = (
                weekday is None or _WEEKDAYS[weekday[1].casefold()] == day.weekday()
            )
            return datetime.combine(day, start), consistent
    for match in _WEEKDAY_SLOT.finditer(text):
        if (start := _parse_clock(match)) is not None:
            weekday_index = _WEEKDAYS[match["weekday"].casefold()]
            offset = weekday_index - reference.weekday()
            day = reference + timedelta(
                days=offset + 7 if match["next_week"] else offset % 7
            )
            return datetime.combine(day, start), True
    return None


_BOUNCE = re.compile(
    r"^undeliverable\b|delivery (?:status notification|has failed)|"
    r"could(?: not|n't) be delivered|recipient address rejected",
    re.IGNORECASE,
)
BOOKING_EVENT_TYPES = {"meetingRequest", "meetingAccepted"}
_OOO = re.compile(
    r"^automatic reply:|\bout of (?:the )?office\b|\bon annual leave\b|"
    r"\bi(?:'m| am) away\b",
    re.IGNORECASE,
)
_RETURN = re.compile(
    r"\b(?:back|return(?:ing)?|out of (?:the )?office until)\b", re.IGNORECASE
)
_RANGE_SEPARATOR = re.compile(r"\s*(?:(?:to|through|until)\b|[-–—])\s*", re.IGNORECASE)


def _ooo_return_date(text: str, sent: date) -> date | None:
    marker = _RETURN.search(text)
    if marker and (explicit := _DATE.search(text, marker.end())):
        return _parse_date(explicit, sent)
    first = _DATE.search(text)
    if not first:
        return None
    if separator := _RANGE_SEPARATOR.match(text, first.end()):
        end = _DATE.search(text, separator.end())
        if end:
            if first["iso"] or first["uk"] or first["year"]:
                start = _parse_date(first, sent)
                return _parse_date(end, start or sent)
            return _parse_date(end, sent)
    return _parse_date(first, sent)


_NAME = r"[A-Z][\w’'-]+(?: (?:[A-Z][\w’'-]+|van|von|de|del|da|di))+"
_REFERRALS = (
    re.compile(
        rf"(?i:speak to|reach out to|contact) (?P<name>{_NAME})(?: \((?P<title>[^)]+)\))?"
    ),
    re.compile(rf"(?P<name>{_NAME}) \((?P<title>[^)]+)\) (?i:now covers|handles)"),
    re.compile(rf"(?P<name>{_NAME}), (?i:our) (?P<title>[^,]+), (?i:handles|covers)"),
    re.compile(rf"(?i:financing sits with our) (?P<title>[^,]+), (?P<name>{_NAME})"),
    re.compile(
        rf"(?i:talk to) (?P<name>{_NAME}), "
        rf"(?i:who joined recently as) (?P<title>[^.]+)"
    ),
)
_EMAIL = r"(?P<email>[\w.+%-]+@[\w.-]+\.[a-z]{2,})\b"
_ADJACENT_REFERRAL_EMAIL = re.compile(
    rf"\s*(?:(?:this|at|on|via)\b\s*)?[,:(<]?\s*{_EMAIL}", re.IGNORECASE
)
_EXPLICIT_REFERRAL_EMAIL = re.compile(
    rf"\b(?:(?:their|her|his) email(?: is|:)|"
    rf"(?:reach|email) (?:them|her|him) at|copying (?:them|her|him) here:)\s*{_EMAIL}",
    re.IGNORECASE,
)
_DECLINE = re.compile(
    r"\b(?:remove me|unsubscribe|not interested|we'll pass|not for us|"
    r"decided against it|signed a debt facility|stay equity-only)\b",
    re.IGNORECASE,
)
_DEFERRAL = re.compile(
    r"\b(?:not (?:right )?now|not for now|well funded for now|fully funded until|"
    r"not a priority|at the moment|mid-raise|check back|revisit|reconnect once|"
    r"parked all financing conversations|"
    r"(?:look at|looking at) debt (?:until )?after)\b",
    re.IGNORECASE,
)
_BOOKING = re.compile(
    r"\b(?:confirmed|booked in|grabbed a slot|see you|speak then|talk then|"
    r"works(?: for me)?|it is|is good for me|invite sent|sent (?:an|the) invite|"
    r"invitation in your calendar)\b",
    re.IGNORECASE,
)
_LIVE = re.compile(
    r"\?|\b(?:happy to (?:chat|talk)|let's talk|come back to you)\b", re.IGNORECASE
)
_RESCHEDULE = re.compile(
    r"\b(?:reschedul(?:e[ds]?|ing)|mov(?:e[ds]?|ing))\b", re.IGNORECASE
)
_RESCHEDULE_REQUEST = re.compile(
    r"(?:^|[.!?]\s+)(?:(?:sorry,\s+)?i (?:can['’]t|cannot) make it(?=[.!?]|$)|"
    r"(?:can|could) we try another (?:day|time)\b)",
    re.IGNORECASE,
)
_BARE_CONFIRMATION = {"confirmed.", "that works."}
_BARE_MEETING_SLOT = re.compile(
    rf"(?:(?:next\s+)?(?:{_WEEKDAY_PATTERN})|"
    rf"(?:(?:{_WEEKDAY_PATTERN})\s+)?{_DATE.pattern}){_TIME.pattern}[.!]?",
    re.IGNORECASE,
)
_SLOT_QUESTION = re.compile(
    r"^(?:is (?:that|this|the slot) (?:available|free|possible)|"
    r"are you (?:available|free)(?: then| at that time)|"
    r"(?:does|would) (?:that|this|the slot) work)\b",
    re.IGNORECASE,
)
_SLOT_OFFER = re.compile(
    r"^(?:are (?:we|you) (?:still )?(?:free|available)\b|"
    r"(?:can|could|would) (?:we|you) (?:meet|speak|talk|chat)\b|"
    rf"(?:(?:can|could|would) (?:we|you) (?:do|make)|would|does|is) "
    rf"(?=(?:next )?(?:{_WEEKDAY_PATTERN})\b|{_DATE.pattern}))",
    re.IGNORECASE,
)
_WRITTEN_MOVE = re.compile(
    r"(?:^|[.!?;]\s+)(?:confirmed[,!]\s+)?"
    r"(?:(?:i|we)(?:['’]ve| have)?|(?:the|our|your) (?:call|meeting|slot) (?:was|has been)) "
    r"(?:rescheduled|moved)(?: (?:the|our|your) (?:call|meeting|slot))? to\b",
    re.IGNORECASE,
)


def _requests_reschedule(text: str) -> bool:
    return bool(_RESCHEDULE.search(text) or _RESCHEDULE_REQUEST.search(text))


def _has_separate_question(text: str, sent: date) -> bool:
    return any(
        clause.endswith("?")
        and not _SLOT_QUESTION.match(clause)
        and not _requests_reschedule(clause)
        and not (
            _meeting_time(clause, sent) is not None
            and (_SLOT_OFFER.match(clause) or _BARE_MEETING_SLOT.fullmatch(clause[:-1]))
        )
        for clause in re.split(r"(?<=[.!?;])\s+", text)
    )


def written_move_start(text: str, sent: date) -> datetime | None:
    if match := _WRITTEN_MOVE.search(text):
        clause = re.split(r"(?<=[.!?;])\s+", text[match.end() :], maxsplit=1)[0]
        if not clause.endswith("?") and (slot := _meeting_time(clause, sent)):
            return slot[0]
    return None


def _confirmed_meeting_time(text: str, sent: date) -> tuple[datetime, bool] | None:
    previous_was_bare_confirmation = False
    for sentence in re.split(r"(?<=[.!?])\s+", text):
        clauses = [clause.strip() for clause in sentence.split(";")]
        for index, clause in enumerate(clauses):
            next_clause = clauses[index + 1] if index + 1 < len(clauses) else ""
            slot_is_question = clause.endswith("?") or (
                next_clause.endswith("?") and _SLOT_QUESTION.match(next_clause)
            )
            if not slot_is_question and (
                _BOOKING.search(clause)
                or (
                    previous_was_bare_confirmation
                    and _BARE_MEETING_SLOT.fullmatch(clause)
                )
            ):
                if meeting := _meeting_time(clause, sent):
                    return meeting
            previous_was_bare_confirmation = clause.casefold() in _BARE_CONFIRMATION
    return None


@dataclass
class Intent:
    kind: Literal[
        "bounce",
        "ooo",
        "referred",
        "declined",
        "deferred",
        "booked",
        "cancelled",
        "live",
    ]
    extracted: Extracted = field(default_factory=Extracted)
    confident: bool = False
    meeting_date_conflict: bool = False
    reschedules_meeting: bool = False
    has_separate_question: bool = False


def _confirmed_meeting_intent(text: str, sent: date) -> Intent | None:
    slot = _confirmed_meeting_time(text, sent)
    if slot is None:
        return None
    meeting, weekday_matches = slot
    if not weekday_matches:
        return Intent(
            "live",
            meeting_date_conflict=True,
            reschedules_meeting=bool(_RESCHEDULE.search(text)),
            has_separate_question=_has_separate_question(text, sent),
        )
    return Intent("booked", Extracted(meeting=meeting), confident=True)


def is_delivery_failure(message: GraphMessage, text: str) -> bool:
    return bool(_BOUNCE.search(message.subject) or _BOUNCE.search(text))


def read_intent(message: GraphMessage, text: str, *, outbound: bool) -> Intent | None:
    sent = message.sentDateTime.date()
    if message.meetingMessageType == "meetingCancelled":
        start = message.startDateTime
        return Intent("cancelled", Extracted(meeting=start.dateTime if start else None))
    if message.meetingMessageType in BOOKING_EVENT_TYPES:
        start = message.startDateTime
        return Intent(
            "booked",
            Extracted(meeting=start.dateTime if start else None),
            confident=start is not None,
        )
    if message.meetingMessageType:
        return None
    if outbound:
        return _confirmed_meeting_intent(text, sent)
    if is_delivery_failure(message, text):
        return Intent("bounce", confident=True)
    if _OOO.search(message.subject) or _OOO.search(text):
        returning = _ooo_return_date(text, sent)
        return Intent(
            "ooo", Extracted(return_date=returning), confident=returning is not None
        )
    for pattern in _REFERRALS:
        referral = pattern.search(text)
        if referral:
            email = _ADJACENT_REFERRAL_EMAIL.match(
                text, referral.end()
            ) or _EXPLICIT_REFERRAL_EMAIL.search(text, referral.end())
            contact = ReferredContact(
                name=referral["name"],
                title=referral["title"],
                email=email["email"] if email else None,
            )
            return Intent(
                "referred", Extracted(referred_contact=contact), confident=True
            )
    if _DECLINE.search(text):
        return Intent("declined", confident=True)
    if _DEFERRAL.search(text):
        return Intent(
            "deferred",
            Extracted(revisit_date=_revisit_date(text, sent)),
            confident=True,
        )
    if confirmation := _confirmed_meeting_intent(text, sent):
        return confirmation
    return Intent(
        "live",
        confident=bool(_LIVE.search(text)),
        reschedules_meeting=_requests_reschedule(text),
        has_separate_question=_has_separate_question(text, sent),
    )
