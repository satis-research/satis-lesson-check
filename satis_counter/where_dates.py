"""Dates in a job's own instructions, for `satis_counter.where`: found by shape, without a model.

The text is read in memory and never kept: only the latest date comes back. What the date means (a start,
an end, a deadline) is not known here. Three shapes are read:

- `YYYY-MM-DD`;
- a month's name or its short form with a day, in either order, with or without a year ("Dec 15",
  "15th of December 2026"); of a range in one month ("Dec 15-23", "Dec 15 to 23") both days;
- month-day pairs with `/` or `-` ("12/15"; "12/15/2026" too), only when the text holds at least two: a
  single one is as often a fraction or a range.

A date without a year is read as the one nearest the page's last day.
"""

from __future__ import annotations

import re
from datetime import date

#: "soon": from the page's last day up to this many days after it.
SOON_DAYS = 14
MIN_PAIRS = 2
MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
_MONTH = (
    r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?"
    r"|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\b\.?"
)
#: Never across a line's end: "in December" and a list's "1." on the next line are no date.
_GAP = r"[ \t\u00a0]"
_DAY = r"(\d{1,2})(?:st|nd|rd|th)?\b(?!:\d)"
_YEAR = rf"(?:(?:,?{_GAP}+|-)((?:19|20)\d\d)\b(?!:))?"
ISO = re.compile(r"(?<!\d)(\d{4})-(\d\d)-(\d\d)(?!\d)")
#: Month first is tried first at each place, and what matched is not read again: in "Dec 28-Jan 3" the
#: 28 is December's.
NAMED = re.compile(
    rf"\b({_MONTH})(?:{_GAP}+(?:the{_GAP}+)?|-){_DAY}"
    rf"(?:{_GAP}*(?:-|\u2013|\u2014|to|until|through){_GAP}*{_DAY}(?!{_GAP}*{_MONTH}))?{_YEAR}"
    rf"|\b{_DAY}(?:\.?{_GAP}*|-)(?:of{_GAP}+)?({_MONTH}){_YEAR}",
    re.IGNORECASE,
)
PAIRS = (
    re.compile(r"(?<![\w/.:])(\d{1,2})/(\d{1,2})(?:/(\d{4}))?(?![\w/]|[.:]\d)"),
    re.compile(r"(?<![\w/.:-])(\d{1,2})-(\d{1,2})(?:-(\d{4}))?(?![\w/-]|[.:]\d)"),
)


def _day(year: int, month: int, day: int) -> date | None:
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _read(year: str | None, month: int, day: str, last_day: date) -> date | None:
    """The date, or None when there is no such day; without a year, the one nearest `last_day`."""
    if year:
        return _day(int(year), month, int(day))
    # 8 years each way: two 29 Februaries can be 8 years apart
    near = (_day(y, month, int(day)) for y in range(last_day.year - 8, last_day.year + 9))
    return min((d for d in near if d), key=lambda d: abs((d - last_day).days), default=None)


def latest(text: str, last_day: date) -> date | None:
    """The latest date the text names, or None when it names none."""
    found: list[date | None] = []

    def iso(m: re.Match[str]) -> str:
        found.append(_day(int(m[1]), int(m[2]), int(m[3])))
        return " ; "  # read once: its parts are no month-day pair

    def named(m: re.Match[str]) -> str:
        first, day, to, year, day_before, after, year_after = m.groups()
        if first is None:
            if after == "may":
                return m[0]  # "at most 3 may be listed": the verb
            first, day, year = after, day_before, year_after
        month = MONTHS.index(first[:3].lower()) + 1
        found.extend(_read(year, month, d, last_day) for d in (day, to) if d)
        return " ; "

    text = NAMED.sub(named, ISO.sub(iso, text))
    pairs = [
        _read(m[3], int(m[1]), m[2], last_day)
        for shape in PAIRS
        for m in shape.finditer(text)
        if 1 <= int(m[1]) <= 12
    ]
    pairs = [d for d in pairs if d]
    if len(pairs) >= MIN_PAIRS:
        found += pairs
    return max((d for d in found if d), default=None)


def named_as(day: date | None, last_day: date) -> str | None:
    """The class of the latest date against the page's last day: "past", "soon", "later"; None: no date."""
    if day is None:
        return None
    ahead = (day - last_day).days
    return "past" if ahead < 0 else "soon" if ahead <= SOON_DAYS else "later"
