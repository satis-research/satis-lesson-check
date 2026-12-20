"""The lesson file at its edge: plain text out, proposed lessons in.

    python -m satis_lessons export --lessons-file FILE [--about-file ABOUT] [--for LABEL]
                                   [--format markdown|text]
    python -m satis_lessons import-text --lessons-file FILE --from LABEL [--source FILE|-]

`export_page` is the kept lessons (and the person's kept "about me" entries) as one plain page any
assistant reads; it is printed, never written. `candidates` reads plain text one candidate a line,
and `import_candidates` adds each new one as a `proposed` lesson through the store's own read and
write: nothing is kept here, `review` does that. No new format is defined. Standard library only.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from datetime import date
from pathlib import Path
from typing import Any

from . import about as a
from . import store as s

TITLE = f"# What my agents should know (exported from {s.FORMAT})"
LESSONS_HEADING = "## Corrections I have made"
ABOUT_HEADING = "## About me"
NOTHING = "(nothing kept yet)"
FORMATS = ("markdown", "text")
#: at most this many lessons are added in one run; the rest are counted as `skipped`
ADD_MAX = 200

_BULLET = re.compile(r"^(?:[-*•]|\d+[.)])\s+")
_QUOTES = (('"', '"'), ("'", "'"), ("\u201c", "\u201d"), ("\u2018", "\u2019"))
_FENCE = ("```", "~~~")


def _line(lesson: Mapping[str, Any]) -> str:
    text = " ".join(str(lesson["text"]).split())
    tools = lesson.get("tool") or []
    if s.kind_of(lesson) == "step" and tools:
        text += f" (tools: {', '.join(tools)})"
    return text


def export_page(
    lessons: Iterable[Mapping[str, Any]],
    about_entries: Iterable[Mapping[str, Any]] | None,
    label: str | None,
    fmt: str = "markdown",
) -> str:
    """The kept lessons (in `label`'s scope when one is given), by id, and the kept about entries,
    as one plain page. No id, date, count, label or key is printed."""
    if fmt not in FORMATS:
        raise s.LessonsError("--format is markdown or text")
    chosen = []
    for lesson in lessons:
        if not s.kept(lesson):
            continue
        scope = s.scope_of(lesson)
        if label is not None and scope != "all" and label not in scope:
            continue
        chosen.append(lesson)
    chosen.sort(key=lambda lesson: lesson["id"])
    entries = []
    if about_entries is not None:
        held = a.About(header={"format": a.FORMAT}, entries=[dict(e) for e in about_entries])
        entries = a.select(held, agent=label)
    markdown = fmt == "markdown"
    lines: list[str] = []
    if markdown:
        lines += [TITLE, ""]
    if not chosen and not entries:
        return "\n".join([*lines, NOTHING]) + "\n"
    bullet = "- " if markdown else ""
    if chosen:
        if markdown:
            lines += [LESSONS_HEADING, ""]
        lines += [bullet + _line(lesson) for lesson in chosen]
    if entries:
        if markdown:
            lines += ["", ABOUT_HEADING, ""] if chosen else [ABOUT_HEADING, ""]
        lines += [bullet + " ".join(str(e["text"]).split()) for e in entries]
    return "\n".join(lines) + "\n"


def _unquote(text: str) -> str:
    for left, right in _QUOTES:
        if len(text) >= 2 and text.startswith(left) and text.endswith(right):
            return text[len(left) : -len(right)].strip()
    return text


def read_candidates(text: str) -> tuple[list[str], int]:
    """`(the candidates, how many were over the format's length)`: see `candidates`."""
    found: list[str] = []
    seen: set[str] = set()
    too_long = 0
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or line.startswith(_FENCE):
            continue
        line = _BULLET.sub("", line, count=1).strip()
        line = " ".join(_unquote(line).split())
        if not any(ch.isalpha() for ch in line) or line in seen:
            continue
        seen.add(line)
        if len(line) > s.TEXT_MAX:
            too_long += 1
            continue
        found.append(line)
    return found, too_long


def candidates(text: str) -> list[str]:
    """One candidate lesson a non-empty line: a leading bullet (`-`, `*`, `•`, `1.`, `1)`), the
    white space around it and one pair of surrounding quotes taken off, inner white space collapsed.
    Headings, code fence lines and lines with no letter are passed over; so is a line over the
    format's 300 code points (counted by `read_candidates`) and a repeat of an earlier line."""
    return read_candidates(text)[0]


def import_candidates(
    path: str | Path,
    label: str,
    texts: Iterable[str],
    today: date | None = None,
    too_long: int = 0,
) -> dict[str, int]:
    """Each candidate not already the text of a lesson in the file (any state) added as a proposed
    lesson the agent `label` reported. Counts only: `read`, `added`, `already`, `too_long`,
    `skipped` (over `ADD_MAX` in one run). With nothing added the file is not written.

    `too_long` carries the count `read_candidates` passed over, so `read` covers every candidate.
    """
    if not s._is_label(label):
        raise s.LessonsError("--from is a label: lower-case letters, digits, `.`, `_`, `-`; at most 32")
    path = Path(path).expanduser()
    store = s.read(path) if path.exists() else s.Store(header={"format": s.FORMAT, s.REVIEW_MARK: 1})
    known = {" ".join(str(lesson["text"]).split()) for lesson in store.lessons}
    next_id = max([store.header.get("next_id", 1), *(lesson["id"] + 1 for lesson in store.lessons)])
    day = (today or date.today()).isoformat()
    counts = {"read": too_long, "added": 0, "already": 0, "too_long": too_long, "skipped": 0}
    for raw in texts:
        counts["read"] += 1
        text = " ".join(str(raw).split())
        if not text:
            counts["skipped"] += 1
            continue
        if len(text) > s.TEXT_MAX:
            counts["too_long"] += 1
            continue
        if text in known:
            counts["already"] += 1
            continue
        if counts["added"] >= ADD_MAX:
            counts["skipped"] += 1
            continue
        known.add(text)
        store.lessons.append(
            {
                "id": next_id,
                "text": text,
                "kind": "reply",
                "from": label,
                "state": "proposed",
                "origin": "reported",
                "proposed_on": day,
            }
        )
        next_id += 1
        counts["added"] += 1
    if counts["added"]:
        store.header = dict(store.header) | {"next_id": next_id}
        s.write(path, store)
    return counts
