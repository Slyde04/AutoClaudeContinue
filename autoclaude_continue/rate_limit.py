"""Parse Claude Desktop rate-limit messages into reset times.

Claude Desktop shows a few different strings depending on the limit:

* ``You are out of free messages until tomorrow at 2:30 AM Upgrade``
* ``You hit your 5-hour message limit. It resets at 2:30 AM, or you can
  upgrade for higher limits.``
* ``Your free messages return at 2:30 AM, or keep going now with Pro.``
* ``Try again in 30 minutes`` / ``available again Monday at 9:00 AM``

This module deliberately has no UI Automation or Windows dependencies so it can
be unit-tested on any machine.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, time as dtime, timedelta


@dataclass(frozen=True)
class LimitInfo:
    """A detected rate limit and (when possible) the time it ends."""

    raw: str
    reset_at: datetime | None
    estimated: bool = False
    source: str = "banner"
    confidence: float = 1.0
    matched_rule: str = "legacy"

    @property
    def has_reset_time(self) -> bool:
        return self.reset_at is not None

    @property
    def reset_is_explicit(self) -> bool:
        return self.reset_at is not None and not self.estimated

    @property
    def actionable(self) -> bool:
        return self.confidence >= AUTO_CONFIDENCE_THRESHOLD


@dataclass(frozen=True)
class LimitAssessment:
    """Confidence-scored rate-limit evidence.

    ``info`` is only populated for high-confidence UI sources that may drive
    automatic scheduling.  ``possible`` marks ambiguous or untrusted evidence
    ("Possible limit — verify manually") which must never schedule or send.
    """

    info: LimitInfo | None
    possible: bool
    confidence: float
    source: str
    matched_rule: str = ""
    rejected_reason: str = ""


# Sources that UI adapters may attach to limit evidence.  Only the first group
# can independently trigger scheduling; transcript/sidebar/documentation text
# is never trusted even when it happens to match a banner regex.
SOURCE_CONFIDENCE = {
    "banner": 0.97,
    "status_region": 0.95,
    "modal": 0.95,
    "dialog": 0.93,
    "overlay": 0.9,
    "toast": 0.88,
    "alert": 0.88,
    "provider_status": 0.9,
    "terminal_error": 0.85,
    "transcript": 0.15,
    "conversation": 0.15,
    "sidebar": 0.1,
    "settings": 0.1,
    "documentation": 0.1,
    "generic": 0.25,
}
TRUSTED_SOURCES = frozenset(
    {
        "banner",
        "status_region",
        "modal",
        "dialog",
        "overlay",
        "toast",
        "alert",
        "provider_status",
        "terminal_error",
    }
)
UNTRUSTED_SOURCES = frozenset(
    {"transcript", "conversation", "sidebar", "settings", "documentation", "generic"}
)
AUTO_CONFIDENCE_THRESHOLD = 0.75


def limit_is_active(info: LimitInfo, now: datetime | None = None) -> bool:
    """True while a detected limit still blocks sending.

    A reset time in the past means the banner is stale — Claude and ChatGPT
    often keep showing it after a resume from sleep or after the limit has
    already lifted.  A send must be attempted anyway; the adapter reports a
    real rate limit if one remains.
    """

    if info.reset_at is None:
        return True
    return info.reset_at > (now or datetime.now())


# These are intentionally specific.  The UI contains chat transcripts too, and
# generic words such as "limit" or "resets at" appear in normal conversation.
_LIMIT_PATTERNS = (
    re.compile(r"\bout of free messages\b"),
    re.compile(r"\bout of messages\b"),
    re.compile(r"\bfree messages return\b"),
    re.compile(r"\bmessage limit\b"),
    re.compile(r"\busage limit\b"),
    re.compile(r"\breached your (?:free )?(?:message |usage )?.{0,40}limit\b"),
    re.compile(r"\breached the .{0,40}limit\b"),
    re.compile(r"\blimit reached\b"),
    re.compile(r"\byou hit your .{0,40}limit\b"),
    re.compile(r"\byou(?:'ve| have) hit (?:the|your) .{0,40}limit\b"),
    re.compile(r"\blimit for claude messages\b"),
    re.compile(r"\brate limit exceeded\b"),
    re.compile(r"\brate limited\b"),
    re.compile(r"\bplease wait before trying again\b"),
    re.compile(r"\bwait before trying again\b"),
    re.compile(r"\bkeep chatting with claude pro\b"),
    re.compile(r"\bupgrade to pro for\b"),
    # ChatGPT / Codex desktop
    re.compile(r"\bfree plan limit\b"),
    re.compile(r"\bplus plan limit\b"),
    re.compile(r"\bmessage cap\b"),
    re.compile(r"\busage cap\b"),
    re.compile(r"\bmessage quota\b"),
    re.compile(r"\bdaily limit\b"),
    # The ChatGPT desktop app pauses a chat when its plan limit is reached.
    # This wording only appears in that banner, not in normal conversation.
    re.compile(r"\bchat paused\b"),
    # Keep this specific: normal chat text such as "The rate limit resets at
    # 2:30 AM" must not be mistaken for a banner.
    re.compile(r"\byour limit (?:will )?resets?\b"),
    re.compile(r"\blimits? will reset\b"),
    re.compile(r"\blimit resets? (?:in|tomorrow|tonight)\b"),
    re.compile(r"\byou can send messages again\b"),
    re.compile(r"\bavailable again (?:at|in|on|tomorrow|today|monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b"),
    re.compile(r"\bcome back (?:at|in|on|tomorrow|today|monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b"),
    re.compile(r"\bupgrade to plus\b"),
)

_WHITESPACE_RE = re.compile(r"\s+")
_AMPM_DOT_RE = re.compile(r"\b([ap])\.?\s*m\.?\b")
_REL_TRIGGER_RE = re.compile(r"\b(?:in|after|within)\s+([^.;,]{1,80})")
_HALF_RE = re.compile(r"\bhalf\s+(?:an?\s+)?(hour|hr|minute|min)\b")
_DURATION_TOKEN_RE = re.compile(
    r"(\d+(?:\.\d+)?|an?|one)\s*"
    r"(seconds?|secs?|minutes?|mins?|hours?|hrs?|days?|s|m|h|d)\b"
)

_TIME_AMPM_RE = re.compile(r"(?<!\d)(\d{1,2})(?::(\d{2}))?\s*(am|pm)\b")
_TIME_KEYWORD_RE = re.compile(
    r"\b(?:at|until|by|around|again|return|returns|reset|resets|available|back)\s+"
    r"(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\b"
)

_WEEKDAY_RE = re.compile(
    r"\b(?:(next|this)\s+)?"
    r"(monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b"
)
_WEEKDAYS = {
    "monday": 0,
    "tuesday": 1,
    "wednesday": 2,
    "thursday": 3,
    "friday": 4,
    "saturday": 5,
    "sunday": 6,
}

_MONTHS = {
    "jan": 1,
    "january": 1,
    "feb": 2,
    "february": 2,
    "mar": 3,
    "march": 3,
    "apr": 4,
    "april": 4,
    "may": 5,
    "jun": 6,
    "june": 6,
    "jul": 7,
    "july": 7,
    "aug": 8,
    "august": 8,
    "sep": 9,
    "sept": 9,
    "september": 9,
    "oct": 10,
    "october": 10,
    "nov": 11,
    "november": 11,
    "dec": 12,
    "december": 12,
}
_MONTH_PATTERN = (
    r"jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|"
    r"jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|"
    r"nov(?:ember)?|dec(?:ember)?"
)
_MONTH_DAY_RE = re.compile(
    rf"\b({_MONTH_PATTERN})\s+(\d{{1,2}})(?:st|nd|rd|th)?"
    r"(?:,?\s*(\d{4}))?\b"
)
_DAY_MONTH_RE = re.compile(
    rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+({_MONTH_PATTERN})"
    r"(?:,?\s*(\d{4}))?\b"
)
_DAY_ONLY_RE = re.compile(r"\bon\s+the\s+(\d{1,2})(?:st|nd|rd|th)?\b")

_DURATION_UNITS = {
    "second": 1,
    "seconds": 1,
    "sec": 1,
    "secs": 1,
    "s": 1,
    "minute": 60,
    "minutes": 60,
    "min": 60,
    "mins": 60,
    "m": 60,
    "hour": 3600,
    "hours": 3600,
    "hr": 3600,
    "hrs": 3600,
    "h": 3600,
    "day": 86400,
    "days": 86400,
    "d": 86400,
}

# A reset time that has just passed is kept in the past so the worker retries
# immediately instead of scheduling the same clock time a day later.  This
# matters at the exact reset moment: the banner can linger for a few seconds
# while it is being refreshed.
_RECENT_RESET_GRACE = timedelta(hours=2)


_RULE_NAMES = (
    "out-of-free-messages",
    "out-of-messages",
    "free-messages-return",
    "message-limit",
    "usage-limit",
    "reached-limit",
    "reached-the-limit",
    "limit-reached",
    "you-hit-limit",
    "you-have-hit-limit",
    "claude-message-limit",
    "rate-limit-exceeded",
    "rate-limited",
    "wait-before-retry",
    "wait-before-retry-short",
    "keep-chatting-pro",
    "upgrade-to-pro",
    "free-plan-limit",
    "plus-plan-limit",
    "message-cap",
    "usage-cap",
    "message-quota",
    "daily-limit",
    "chat-paused",
    "your-limit-resets",
    "limits-will-reset",
    "limit-resets-in",
    "send-messages-again",
    "available-again",
    "come-back",
    "upgrade-to-plus",
)


def _matched_rule(text: str) -> str:
    low = _normalize(text)
    for name, pattern in zip(_RULE_NAMES, _LIMIT_PATTERNS):
        if pattern.search(low):
            return name
    return ""


_ANY_LIMIT_RE = re.compile(
    "|".join(f"(?:{pattern.pattern})" for pattern in _LIMIT_PATTERNS)
)


def looks_like_limit(text: str) -> bool:
    """Return True when *text* looks like one of Claude's limit messages."""

    if not text:
        return False
    return _ANY_LIMIT_RE.search(_normalize(text)) is not None


def parse_reset_time(text: str, now: datetime | None = None) -> datetime | None:
    """Parse the reset time from *text*.

    The returned datetime is a naive local datetime.  ``None`` means the text
    did not contain a time we understand; callers should fall back to polling.
    """

    if not text:
        return None
    now = now or datetime.now()
    low = _normalize(text)

    relative = _parse_relative(low, now)
    if relative is not None:
        return relative

    clock = _find_clock(low)
    if clock is not None:
        hour, minute, ampm, time_pos = clock
        context = _find_date_context(low, now)
        dt = _build_datetime(now, hour, minute, ampm, context)
        if dt is not None:
            return dt

    # Explicit "available now" / "back now" style messages.
    if re.search(
        r"\b(?:available|back|reset|resets|return|returns|try again)\s+"
        r"(?:again\s+)?now\b",
        low,
    ):
        return now

    return None


def _clock_is_ambiguous(text: str, now: datetime | None = None) -> bool:
    """True for a bare 12-hour clock time without an AM/PM marker."""

    low = _normalize(text)
    if _parse_relative(low, now or datetime.now()) is not None:
        return False
    clock = _find_clock(low)
    if clock is None:
        return False
    hour, _minute, ampm, _pos = clock
    return ampm is None and 1 <= hour <= 12


def assess_limit(
    text: str,
    *,
    now: datetime | None = None,
    source: str = "banner",
) -> LimitAssessment:
    """Classify rate-limit *text* by evidence source and confidence.

    Only trusted UI regions (banner/status/modal/toast/terminal error) can
    produce an actionable :class:`LimitInfo`.  Transcript, sidebar, settings,
    documentation, and generic text yield a non-actionable "possible" result
    that must never schedule a send.
    """

    source = (source or "banner").strip().lower()
    confidence = float(SOURCE_CONFIDENCE.get(source, 0.2))
    if not text or not looks_like_limit(text):
        return LimitAssessment(
            info=None,
            possible=False,
            confidence=0.0,
            source=source,
            rejected_reason="no limit phrase",
        )
    rule = _matched_rule(text)
    if source in UNTRUSTED_SOURCES or source not in TRUSTED_SOURCES:
        return LimitAssessment(
            info=None,
            possible=True,
            confidence=confidence,
            source=source,
            matched_rule=rule,
            rejected_reason=f"untrusted source: {source}",
        )
    now = now or datetime.now()
    reset = parse_reset_time(text, now)
    ambiguous = reset is not None and _clock_is_ambiguous(text, now)
    if reset is not None:
        confidence = min(1.0, confidence + 0.02)
    else:
        confidence = max(0.0, confidence - 0.15)
    info = LimitInfo(
        raw=text,
        reset_at=reset,
        estimated=reset is None or ambiguous,
        source=source,
        confidence=round(confidence, 3),
        matched_rule=rule,
    )
    if confidence < AUTO_CONFIDENCE_THRESHOLD:
        return LimitAssessment(
            info=None,
            possible=True,
            confidence=info.confidence,
            source=source,
            matched_rule=rule,
            rejected_reason="below confidence threshold",
        )
    return LimitAssessment(
        info=info,
        possible=False,
        confidence=info.confidence,
        source=source,
        matched_rule=rule,
    )


def limit_info(
    text: str,
    now: datetime | None = None,
    *,
    source: str = "banner",
) -> LimitInfo | None:
    """Return a :class:`LimitInfo` when *text* is a trusted limit message."""

    assessment = assess_limit(text, now=now, source=source)
    return assessment.info


def describe_assessment(assessment: LimitAssessment) -> str:
    """Short diagnostics line; never includes conversation/prompt text."""

    info = assessment.info
    parts = [
        f"source={assessment.source}",
        f"confidence={assessment.confidence:.2f}",
        f"rule={assessment.matched_rule or 'none'}",
    ]
    if info is not None:
        parts.append(
            "reset="
            + (
                info.reset_at.isoformat(timespec="minutes")
                if info.reset_at is not None
                else "unknown"
            )
        )
        parts.append("reset_kind=" + ("estimated" if info.estimated else "explicit"))
        parts.append("action=schedule")
    else:
        parts.append("action=none")
        parts.append(
            "rejected=" + (assessment.rejected_reason or "not actionable")
        )
    return "; ".join(parts)


def format_reset_time(dt: datetime, now: datetime | None = None) -> str:
    """Human-readable reset time for the GUI/log."""

    now = now or datetime.now()
    if dt.date() == now.date():
        prefix = "today"
    elif dt.date() == now.date() + timedelta(days=1):
        prefix = "tomorrow"
    else:
        prefix = dt.strftime("%a, %b %d")
    return f"{prefix} at {dt.strftime('%I:%M %p').lstrip('0')}"


def format_duration(seconds: float) -> str:
    """Format a number of seconds as a compact duration."""

    seconds = max(0, int(seconds))
    days, rem = divmod(seconds, 86400)
    hours, rem = divmod(rem, 3600)
    minutes, secs = divmod(rem, 60)
    if days:
        return f"{days}d {hours}h {minutes}m"
    if hours:
        return f"{hours}h {minutes}m {secs}s"
    if minutes:
        return f"{minutes}m {secs}s"
    return f"{secs}s"


# ---------------------------------------------------------------------------
# Internals
# ---------------------------------------------------------------------------


def _normalize(text: str) -> str:
    text = (
        text.replace("\u00a0", " ")
        .replace("\u202f", " ")
        .replace("\u2019", "'")
        .replace("\u2018", "'")
        .replace("\u2013", "-")
        .replace("\u2014", "-")
    )
    text = _WHITESPACE_RE.sub(" ", text).strip().lower()
    text = _AMPM_DOT_RE.sub(lambda m: m.group(1) + "m", text)
    return text


def _parse_relative(text: str, now: datetime) -> datetime | None:
    trigger = _REL_TRIGGER_RE.search(text)
    if not trigger:
        return None
    chunk = trigger.group(1)

    half = _HALF_RE.search(chunk)
    if half:
        unit = half.group(1)
        seconds = 1800 if unit.startswith("h") else 30
        return now + timedelta(seconds=seconds)

    total = 0.0
    found = False
    for match in _DURATION_TOKEN_RE.finditer(chunk):
        amount_text, unit = match.group(1), match.group(2)
        if amount_text in ("a", "an", "one"):
            amount = 1.0
        else:
            amount = float(amount_text)
        multiplier = _DURATION_UNITS.get(unit)
        if multiplier is None:
            continue
        total += amount * multiplier
        found = True
    if not found:
        return None
    # A duration of zero is not useful.
    if total <= 0:
        return None
    return now + timedelta(seconds=total)


def _find_clock(text: str) -> tuple[int, int, str | None, int] | None:
    """Return ``(hour, minute, ampm, position)`` for the first clock time."""

    for match in _TIME_AMPM_RE.finditer(text):
        hour = int(match.group(1))
        minute = int(match.group(2) or 0)
        ampm = match.group(3)
        if 1 <= hour <= 12 and 0 <= minute <= 59:
            return hour, minute, ampm, match.start(1)

    for match in _TIME_KEYWORD_RE.finditer(text):
        hour = int(match.group(1))
        minute = int(match.group(2) or 0)
        ampm = match.group(3)
        # "at 5" is too ambiguous, but "at 5 pm" and "at 5:00" are fine.
        if ampm is None and match.group(2) is None:
            continue
        if 0 <= hour <= 23 and 0 <= minute <= 59:
            return hour, minute, ampm, match.start(1)
    return None


def _find_date_context(text: str, now: datetime) -> "_DateContext":
    if re.search(r"\b(?:tomorrow|next day)\b", text):
        return _DateContext(kind="tomorrow", value=now.date() + timedelta(days=1))

    if re.search(r"\b(?:today|tonight|this evening|this afternoon|this morning)\b", text):
        return _DateContext(kind="today", value=now.date())

    weekday = _WEEKDAY_RE.search(text)
    if weekday:
        modifier, name = weekday.group(1), weekday.group(2)
        target = _WEEKDAYS[name]
        delta = (target - now.weekday()) % 7
        value = now.date() + timedelta(days=delta)
        return _DateContext(
            kind="weekday",
            value=value,
            next_week=modifier == "next",
            weekday=target,
        )

    month_day = _MONTH_DAY_RE.search(text)
    if month_day:
        month = _MONTHS[month_day.group(1)]
        day = int(month_day.group(2))
        year = int(month_day.group(3)) if month_day.group(3) else now.year
        value = _safe_date(year, month, day)
        if value is not None:
            if not month_day.group(3) and value < now.date() - timedelta(days=1):
                value = _safe_date(year + 1, month, day) or value
            return _DateContext(kind="date", value=value)

    day_month = _DAY_MONTH_RE.search(text)
    if day_month:
        day = int(day_month.group(1))
        month = _MONTHS[day_month.group(2)]
        year = int(day_month.group(3)) if day_month.group(3) else now.year
        value = _safe_date(year, month, day)
        if value is not None:
            if not day_month.group(3) and value < now.date() - timedelta(days=1):
                value = _safe_date(year + 1, month, day) or value
            return _DateContext(kind="date", value=value)

    day_only = _DAY_ONLY_RE.search(text)
    if day_only:
        day = int(day_only.group(1))
        year, month = now.year, now.month
        value = _safe_date(year, month, day)
        if value is None or value < now.date():
            month += 1
            if month > 12:
                month = 1
                year += 1
            value = _safe_date(year, month, day)
        if value is not None:
            return _DateContext(kind="date", value=value)

    return _DateContext(kind=None, value=None)


@dataclass
class _DateContext:
    kind: str | None
    value: date | None
    next_week: bool = False
    weekday: int | None = None


def _build_datetime(
    now: datetime,
    hour: int,
    minute: int,
    ampm: str | None,
    context: _DateContext,
) -> datetime | None:
    if ampm == "am":
        hours = [0 if hour == 12 else hour]
    elif ampm == "pm":
        hours = [12 if hour == 12 else hour + 12]
    else:
        if hour > 23:
            return None
        if hour == 0:
            hours = [0]
        elif hour > 12:
            hours = [hour]
        elif hour == 12:
            hours = [12, 0]
        else:
            hours = [hour, hour + 12]

    if context.value is not None:
        candidates = [
            datetime.combine(context.value, dtime(h, minute))
            for h in hours
        ]
        future = [dt for dt in candidates if dt > now]
        if future:
            result = min(future, key=lambda dt: dt - now)
        else:
            result = min(candidates)
    else:
        candidates = [
            datetime.combine(now.date(), dtime(h, minute)) for h in hours
        ]
        if ampm is not None:
            # The reset banner frequently stays visible for a moment after the
            # reset.  A clock time a few minutes in the past means "retry now",
            # not "wait until the same time tomorrow".
            recent = [
                dt
                for dt in candidates
                if now - _RECENT_RESET_GRACE <= dt <= now
            ]
            if recent:
                return max(recent)
        future = [dt for dt in candidates if dt > now]
        if future:
            result = min(future, key=lambda dt: dt - now)
        else:
            result = min(dt + timedelta(days=1) for dt in candidates)

    if context.kind == "weekday":
        if context.next_week and result.date() == now.date():
            result += timedelta(days=7)
        elif result <= now:
            result += timedelta(days=7)
    return result


def _safe_date(year: int, month: int, day: int) -> date | None:
    try:
        return date(year, month, day)
    except ValueError:
        return None
