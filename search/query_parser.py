"""Turn phrases such as "yesterday" or "last week" into a time filter."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

_WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
_PARTS_OF_DAY = {"morning": (5, 11), "afternoon": (12, 16), "evening": (17, 21)}

_DATE_PATTERN = re.compile(
    r"\b(?:"
    r"(?P<days_ago>\d{1,3})\s+days?\s+ago"
    r"|(?:in\s+the\s+)?(?:last|past)\s+(?P<last_n>\d{1,3})\s+days"
    r"|(?P<relative>today|yesterday)(?:\s+(?P<part>morning|afternoon|evening))?"
    r"|this\s+(?P<this_part>morning|afternoon|evening)"
    r"|(?P<span_which>this|last)\s+(?P<span>week|month)"
    rf"|(?P<prefix>on|last)\s+(?P<weekday>{'|'.join(_WEEKDAYS)})"
    r")\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class ParsedQuery:
    text: str  # the query without the date phrase
    start: float | None = None
    end: float | None = None
    hour_from: int | None = None
    hour_to: int | None = None
    date_label: str = ""


def parse_query(query: str, now: datetime | None = None) -> ParsedQuery:
    now = now or datetime.now()
    match = _DATE_PATTERN.search(query)
    if not match:
        return ParsedQuery(query.strip())
    today = now.date()
    hours: tuple[int | None, int | None] = (None, None)
    first = last = today

    if match["days_ago"]:
        first = last = today - timedelta(days=int(match["days_ago"]))
    elif match["last_n"]:
        first = today - timedelta(days=max(int(match["last_n"]) - 1, 0))
    elif match["relative"]:
        if match["relative"].lower() == "yesterday":
            first = last = today - timedelta(days=1)
        if match["part"]:
            hours = _PARTS_OF_DAY[match["part"].lower()]
    elif match["this_part"]:
        hours = _PARTS_OF_DAY[match["this_part"].lower()]
    elif match["span"]:
        previous = match["span_which"].lower() == "last"
        if match["span"].lower() == "week":
            first = today - timedelta(days=today.weekday())
            if previous:
                first, last = first - timedelta(days=7), first - timedelta(days=1)
        else:
            first = today.replace(day=1)
            if previous:
                last = first - timedelta(days=1)
                first = last.replace(day=1)
    else:
        target = _WEEKDAYS.index(match["weekday"].lower())
        back = (today.weekday() - target) % 7
        if back == 0 and match["prefix"].lower() == "last":
            back = 7
        first = last = today - timedelta(days=back)

    remaining = (query[: match.start()] + " " + query[match.end() :]).strip()
    return ParsedQuery(
        text=re.sub(r"\s+", " ", remaining),
        start=_midnight(first),
        end=_midnight(last + timedelta(days=1)),
        hour_from=hours[0],
        hour_to=hours[1],
        date_label=match.group(0),
    )


def _midnight(day: date) -> float:
    return datetime.combine(day, time.min).timestamp()
