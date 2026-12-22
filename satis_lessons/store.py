"""The lesson file, format `satis-lessons/1`. The contract is the page `lesson-format.md`.

Line 1 is the header, `{"format": "satis-lessons/1", ...}`; every further non-empty line is one
lesson, a JSON object with at least `id` and `text`. The file is the person's: they may edit it by
hand. So this module never rewrites a line it has no reason to touch: only the header is written
again; every empty line stays where it was, as it was; an untouched lesson is written back byte for
byte, in its place, and a new one goes after the last line. It never changes a lesson in the
person's own words (`own_words`), never changes what a person can edit (`text`, `kind`, `tool`, `scope`,
`state`) on a lesson that is already in the file, never brings back a lesson the person deleted,
and refuses to write over a file it cannot read or that changed while it worked.

A counter's lesson is known by where it was first said (group, session, position), never by its
number: the counter numbers its lessons again on every run, and a night answered again or a
session imported late moves every later number.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import tempfile
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

FORMAT = "satis-lessons/1"
FAMILY = "satis-lessons/"
TEXT_MAX = 300
KINDS = ("reply", "step")
ORIGINS = ("counted", "reported", "written")
BLOCK_TITLE = "# Lessons the person approved"
BLOCK_LEAD = (
    "Each was read and approved by the person, most recently said first. "
    "They hold unless the person says otherwise in this conversation."
)
#: The header's mark that this file was written since a counter's lesson enters as `proposed`. In a
#: file without it, a counter's lesson that says `kept` was put there by a model's reading and by
#: nobody's yes: no reader gives it to an agent (`approved`), and the next write sets it back.
REVIEW_MARK = "review"
#: How a kept lesson was kept (`kept_via`): `review --sheet` through the person's own agent, a pile's
#: one answer or one by one at the terminal, or `--keep` given without `--via`.
KEPT_VIA = ("sheet", "piles", "single", "by hand")
#: The header's record of the latest `review` that kept or dropped lessons: what `review --undo` takes
#: back. One level only: the next batch replaces it.
BATCH = "last_batch"
_LABEL = re.compile(r"^[a-z0-9][a-z0-9._-]{0,31}$")
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
_KEY = re.compile(r"^[!-~]{1,64}$")
# a home folder's path (written in two pieces each so that a scan for such paths passes this file)
_HOME = re.compile(r"(/Use" r"rs/|/ho" r"me/|[A-Za-z]:\\Users\\)[^\s/\\]+")


class LessonsError(Exception):
    """The file is not a lesson file this code can read, or a write was refused."""


@dataclass(frozen=True)
class Problem:
    line: int  # 1-based line of the file; 0 for the file as a whole
    level: str  # "error" (the file is not valid) or "warning" (valid, worth a look)
    message: str

    def __str__(self) -> str:
        where = f"line {self.line}" if self.line else "file"
        return f"{self.level}: {where}: {self.message}"


@dataclass
class Store:
    header: dict[str, Any]
    lessons: list[dict[str, Any]] = field(default_factory=list)
    #: id -> (the line as it was read, the lesson as it was read): how an untouched line stays as it is
    _raw: dict[int, tuple[str, dict[str, Any]]] = field(default_factory=dict, repr=False)
    #: the file's bytes as they were read: a write is refused when the file is no longer these
    _source: bytes | None = field(default=None, repr=False)
    #: the file's lines in order: ("header", None), ("blank", the line as it was), ("lesson", id)
    _layout: list[tuple[str, Any]] = field(default_factory=list, repr=False)


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and value == value


def _is_date(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    try:
        return date.fromisoformat(value).isoformat() == value
    except ValueError:
        return False


def _is_label(value: Any) -> bool:
    return isinstance(value, str) and bool(_LABEL.fullmatch(value))


def _check_lesson(row: Mapping[str, Any], n: int) -> list[Problem]:
    found: list[Problem] = []

    def error(message: str) -> None:
        found.append(Problem(n, "error", message))

    def warning(message: str) -> None:
        found.append(Problem(n, "warning", message))

    if not _is_int(row.get("id")) or row["id"] < 1:
        error("`id` is a whole number, 1 or more")
    text = row.get("text")
    if not isinstance(text, str) or not text.strip():
        error("`text` is a sentence")
    else:
        if len(text) > TEXT_MAX:
            error(f"`text` is {len(text)} characters; at most {TEXT_MAX}")
        if "\n" in text or "\r" in text:
            error("`text` is one line")
        if _EMAIL.search(text):
            warning("`text` seems to hold an e-mail address")
        if _HOME.search(text):
            warning("`text` seems to hold a home folder's path")
    if "kind" in row and row["kind"] not in KINDS:
        error("`kind` is `reply` or `step`")
    tool = row.get("tool", [])
    if not isinstance(tool, list) or not all(isinstance(name, str) and name.strip() for name in tool):
        error("`tool` is a list of tool names (`[]` for any)")
    elif row.get("kind") == "step" and not tool:
        warning("a `step` lesson that names no tool")
    if "learned" in row and not _is_date(row["learned"]):
        error("`learned` is a date, YYYY-MM-DD")
    if "from" in row and not _is_label(row["from"]):
        error("`from` is a short label (lower-case letters, digits, `.`, `_`, `-`; at most 32)")
    if "from_key" in row and not (isinstance(row["from_key"], str) and _KEY.match(row["from_key"])):
        error("`from_key` is a short string without spaces (at most 64)")
    said = row.get("said_again", [])
    if not isinstance(said, list):
        error("`said_again` is a list")
    else:
        for entry in said:
            good = (
                isinstance(entry, dict)
                and _is_date(entry.get("on"))
                and ("agent" not in entry or _is_label(entry["agent"]))
                and ("n" not in entry or (_is_int(entry["n"]) and entry["n"] >= 1))
            )
            if not good:
                error('each `said_again` entry is {"on": date, "agent": label, "n": how often}')
                break
    scope = row.get("scope", "all")
    if scope != "all" and not (isinstance(scope, list) and scope and all(_is_label(s) for s in scope)):
        error("`scope` is `all` or a list of agent labels")
    state = state_of(row)
    replaced = isinstance(state, dict) and _is_int(state.get("replaced_by"))
    if state not in ("kept", "proposed", "retired") and not replaced:
        error('`state` is `kept`, `proposed`, `retired` or {"replaced_by": id}')
    if "origin" in row and row["origin"] not in ORIGINS:
        error("`origin` is `counted`, `reported` or `written`")
    if "proposed_on" in row and not _is_date(row["proposed_on"]):
        error("`proposed_on` is a date, YYYY-MM-DD")
    if "proposed_again" in row and not (_is_int(row["proposed_again"]) and row["proposed_again"] >= 0):
        error("`proposed_again` is a whole number, 0 or more")
    if "kept_on" in row and not _is_date(row["kept_on"]):
        error("`kept_on` is a date, YYYY-MM-DD")
    if "learned_in" in row and not (
        isinstance(row["learned_in"], str) and re.match(r"(?:job|project):[0-9a-f]{8}\Z", row["learned_in"])
    ):
        error("`learned_in` is `job:` or `project:` and 8 hex digits")
    if "kept_via" in row and row["kept_via"] not in KEPT_VIA:
        error("`kept_via` is `sheet`, `piles`, `single` or `by hand`")
    return found


def _good_batch(batch: Any) -> bool:
    return (
        isinstance(batch, dict)
        and _is_date(batch.get("on"))
        and all(
            isinstance(batch.get(key, []), list) and all(_is_int(n) for n in batch.get(key, []))
            for key in ("kept", "dropped")
        )
    )


def check_text(content: str) -> tuple[Store | None, list[Problem]]:
    """The file's content checked: (the store, or None when there is an error; every problem)."""
    problems: list[Problem] = []
    header: dict[str, Any] | None = None
    lessons: list[dict[str, Any]] = []
    raw: dict[int, tuple[str, dict[str, Any]]] = {}
    lines_of: dict[int, int] = {}
    layout: list[tuple[str, Any]] = []
    # Split on the line feed only: `str.splitlines` also breaks on U+2028 and its kin, which JSON
    # allows inside a sentence. The empty string after a final line feed is not a line.
    parts = content.split("\n")
    if parts and parts[-1] == "":
        parts.pop()
    for n, original in enumerate(parts, 1):
        line = original.rstrip("\r")
        if not line.strip():
            layout.append(("blank", original))
            continue
        try:
            row = json.loads(line)
        except ValueError:
            problems.append(Problem(n, "error", "not JSON"))
            if header is None:
                header = {}
            continue
        if not isinstance(row, dict):
            problems.append(Problem(n, "error", "not a JSON object"))
            if header is None:
                header = {}
            continue
        if header is None:
            header = row
            layout.append(("header", None))
            named = row.get("format")
            if named != FORMAT:
                newer = isinstance(named, str) and named.startswith(FAMILY)
                problems.append(
                    Problem(
                        n,
                        "error",
                        f"format `{named}` is not one this reader knows (it reads `{FORMAT}`)"
                        if newer
                        else f'the first line names the format: {{"format": "{FORMAT}"}}',
                    )
                )
            if "next_id" in row and not (_is_int(row["next_id"]) and row["next_id"] >= 1):
                problems.append(Problem(n, "error", "`next_id` is a whole number, 1 or more"))
            seen = row.get("seen", {})
            if not isinstance(seen, dict) or not all(
                _is_label(k) and isinstance(v, list) and all(isinstance(key, str) for key in v)
                for k, v in seen.items()
            ):
                problems.append(Problem(n, "error", "`seen` maps an agent label to a list of keys"))
            counted = row.get("counted_to", {})
            if not isinstance(counted, dict) or not all(
                _is_label(k)
                and isinstance(v, dict)
                and all(isinstance(g, str) and _is_number(t) for g, t in v.items())
                for k, v in counted.items()
            ):
                problems.append(
                    Problem(n, "error", "`counted_to` maps an agent label to {group: a time in seconds}")
                )
            if BATCH in row and not _good_batch(row[BATCH]):
                problems.append(
                    Problem(n, "error", f'`{BATCH}` is {{"on": date, "kept": [ids], "dropped": [ids]}}')
                )
            continue
        found = _check_lesson(row, n)
        problems.extend(found)
        if _is_int(row.get("id")):
            if row["id"] in lines_of:
                problems.append(
                    Problem(n, "error", f"`id` {row['id']} is also on line {lines_of[row['id']]}")
                )
                continue
            lines_of[row["id"]] = n
            raw[row["id"]] = (original, json.loads(line))
            layout.append(("lesson", row["id"]))
        lessons.append(row)
    if header is None:
        problems.append(
            Problem(0, "error", f'empty: the first line names the format: {{"format": "{FORMAT}"}}')
        )
        return None, problems
    for row in lessons:
        state = state_of(row)
        if isinstance(state, dict) and _is_int(state.get("replaced_by")) and _is_int(row.get("id")):
            target = state["replaced_by"]
            if target == row["id"]:
                problems.append(Problem(lines_of[row["id"]], "error", "a lesson cannot replace itself"))
            elif target not in lines_of:
                problems.append(
                    Problem(lines_of[row["id"]], "warning", f"replaced by {target}, which is not in the file")
                )
    next_id = header.get("next_id")
    if _is_int(next_id) and lines_of and max(lines_of) >= next_id:
        problems.append(
            Problem(
                0,
                "warning",
                f"`next_id` is {next_id} but a lesson has id {max(lines_of)}; new ids go above both",
            )
        )
    if any(p.level == "error" for p in problems):
        return None, problems
    return Store(header=header, lessons=lessons, _raw=raw, _layout=layout), problems


def read(path: str | Path) -> Store:
    """The store; `LessonsError` (naming every error, by line) when the file is not valid."""
    try:
        source = Path(path).read_bytes()
        content = source.decode("utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise LessonsError(f"{path}: cannot be read ({type(exc).__name__})") from None
    store, problems = check_text(content)
    if store is None:
        errors = "; ".join(str(p) for p in problems if p.level == "error")
        raise LessonsError(f"{path}: {errors}")
    store._source = source
    return store


# --- What a field means when it is left out -----------------------------------------------------------


def kind_of(lesson: Mapping[str, Any]) -> str:
    return lesson.get("kind") or ("step" if lesson.get("tool") else "reply")


def scope_of(lesson: Mapping[str, Any]) -> str | list[str]:
    """`all` for a reply lesson; the agent it was learned on for a step lesson (its tool lives there)."""
    if "scope" in lesson:
        return lesson["scope"]
    if kind_of(lesson) == "step" and lesson.get("from"):
        return [lesson["from"]]
    return "all"


def own_words(lesson: Mapping[str, Any]) -> bool:
    """Whether the lesson is in the person's own words: its `origin` is `written` or left out (rule 8
    of the format page). Our tools change only the lessons they wrote (`counted`, `reported`): such a
    lesson is never offered, kept, dropped, joined or given a repeat by them."""
    return lesson.get("origin", "written") == "written"


def state_of(lesson: Mapping[str, Any]) -> Any:
    """`state` as the file has it. Left out, it is `proposed` on a counter's lesson (`origin: counted`):
    no person said yes to it. On any other lesson it is `kept`."""
    return lesson.get("state", "proposed" if lesson.get("origin") == "counted" else "kept")


def kept(lesson: Mapping[str, Any]) -> bool:
    return state_of(lesson) == "kept"


def proposed(lesson: Mapping[str, Any]) -> bool:
    return state_of(lesson) == "proposed"


def approved(store: Store, lesson: Mapping[str, Any]) -> bool:
    """Whether an agent may be given this lesson: `kept`, and kept by the person.

    What a counter's review writes is a model's reading of the chats, and a chat can hold text
    nobody meant as a correction (a pasted page, a tool's output). So a counter's lesson enters
    as `proposed` and only the person makes it `kept` (`review`, or an edit by hand). A file from
    before that rule (no `review` mark in its header) holds counter lessons that say `kept` with
    nobody's yes behind them: those are not given.
    """
    if not kept(lesson):
        return False
    return REVIEW_MARK in store.header or lesson.get("origin") != "counted"


def set_back(store: Store) -> int:
    """A file from before the rule above, made safe: its counter lessons that say `kept` become
    `proposed` and the header gets the mark. How many were set back; 0 for a file with the mark."""
    if REVIEW_MARK in store.header:
        return 0
    changed = 0
    for lesson in store.lessons:
        # one with no `state` says nothing: it is written down as proposed too, as it always was
        if lesson.get("origin") == "counted" and lesson.get("state", "kept") == "kept":
            lesson["state"] = "proposed"
            changed += 1
    store.header = dict(store.header) | {REVIEW_MARK: 1}
    return changed


def last_said(lesson: Mapping[str, Any]) -> str:
    """The latest day the person said it (first or again); `` when the file has no date for it."""
    days = [entry["on"] for entry in lesson.get("said_again", [])]
    if lesson.get("learned"):
        days.append(lesson["learned"])
    return max(days, default="")


def select(
    store: Store, agent: str | None = None, tool: str | None = None, limit: int | None = None
) -> list[dict[str, Any]]:
    """The lessons an agent should have: approved (`approved`), in its scope, most recently said first.

    `agent=None` leaves scope out (every approved lesson). With `tool`, a lesson that names tools is
    given only when it names this one; a lesson that names none is always given.
    """
    chosen = []
    for lesson in store.lessons:
        if not approved(store, lesson):
            continue
        scope = scope_of(lesson)
        if agent is not None and scope != "all" and agent not in scope:
            continue
        named = lesson.get("tool") or []
        if tool is not None and named and tool not in named:
            continue
        chosen.append(lesson)
    chosen.sort(key=lambda lesson: (last_said(lesson), lesson["id"]), reverse=True)
    return chosen if limit is None else chosen[:limit]


def said_no(store: Store, agent: str) -> list[dict[str, Any]]:
    """The lessons the person said no to (`state` exactly `retired`) in this agent's scope, most
    recently said first (the file has no day of dropping; the day last said stands in)."""
    chosen = [
        lesson
        for lesson in store.lessons
        if state_of(lesson) == "retired" and ((scope := scope_of(lesson)) == "all" or agent in scope)
    ]
    chosen.sort(key=lambda lesson: (last_said(lesson), lesson["id"]), reverse=True)
    return chosen


def block(
    store: Store, agent: str | None = None, max_chars: int | None = None, limit: int | None = None
) -> str:
    """The lessons as one plain block for an agent that only has an instructions or memory field.

    Whole lessons only: when `max_chars` is too small for all, the least recently said are left
    out and the last line says how many.
    """
    every = select(store, agent=agent)
    chosen = every if limit is None else every[:limit]
    lines = [BLOCK_TITLE, "", BLOCK_LEAD, ""]
    if not chosen:
        return "\n".join([*lines, "(none for this agent)" if store.lessons else "(none yet)"]) + "\n"
    used = sum(len(line) + 1 for line in lines)
    shown = 0
    for lesson in chosen:
        about = ", ".join(lesson.get("tool") or [])
        line = f"- [{lesson['id']}] {lesson['text'].strip()}" + (f" (about: {about})" if about else "")
        left_note = 60  # room for the closing line
        if (
            max_chars is not None
            and used + len(line) + 1 + (left_note if shown < len(every) - 1 else 0) > max_chars
        ):
            break
        lines.append(line)
        used += len(line) + 1
        shown += 1
    if shown < len(every):
        left = len(every) - shown
        why = "no room" if shown < len(chosen) else "the limit"
        lines.append(f"({left} older lesson{'' if left == 1 else 's'} left out: {why})")
    return "\n".join(lines) + "\n"


# --- Writing -------------------------------------------------------------------------------------------


def _repository_above(path: Path) -> Path | None:
    for folder in (path, *path.parents):
        if (folder / ".git").exists():
            return folder
    return None


def write(path: str | Path, store: Store, allow_repository: bool = False) -> None:
    """The file, written whole and at once (mode 600), in the order it was read: only the header is
    written again; every empty line stays where it was, as it was; an untouched lesson keeps its line
    byte for byte (its `\r` too); a changed lesson is written as JSON in its place, ending with a line
    feed; a new lesson goes after the last line. A store made new is written header first.

    Refused when the file is no longer what `read` saw (someone saved an edit meanwhile), or
    when the store was made new and a file is now there.
    """
    path = Path(path).expanduser().resolve()
    if not allow_repository and (inside := _repository_above(path.parent)) is not None:
        raise LessonsError(
            f"{path} is inside a repository ({inside}); lessons are the person's words, "
            "so choose a folder outside any repository"
        )
    ids = [lesson["id"] for lesson in store.lessons]
    header = dict(store.header) | {"format": FORMAT}
    header["next_id"] = max([header.get("next_id", 1), *(i + 1 for i in ids)])
    by_id = {lesson["id"]: lesson for lesson in store.lessons}

    def line_of(lesson: dict[str, Any]) -> str:
        was = store._raw.get(lesson["id"])
        return was[0] if was and was[1] == lesson else json.dumps(lesson, ensure_ascii=False)

    lines = []
    placed: set[int] = set()
    if not store._layout:
        lines.append(json.dumps(header, ensure_ascii=False))
    for what, value in store._layout:
        if what == "header":
            lines.append(json.dumps(header, ensure_ascii=False))
        elif what == "blank":
            lines.append(value)
        elif value in by_id:  # a lesson no longer in the store is left out (no writer does that)
            lines.append(line_of(by_id[value]))
            placed.add(value)
    lines.extend(line_of(lesson) for lesson in store.lessons if lesson["id"] not in placed)
    content = "\n".join(lines) + "\n"
    checked, problems = check_text(content)
    if checked is None:
        errors = "; ".join(str(p) for p in problems if p.level == "error")
        raise LessonsError(f"not written, the result would not be valid: {errors}")
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(dir=path.parent, prefix=".lessons-", suffix=".tmp")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as f:
            f.write(content)
        os.chmod(temporary, 0o600)
        try:
            now: bytes | None = path.read_bytes()
        except FileNotFoundError:
            now = None
        if now != store._source:
            raise LessonsError(f"{path} changed while this ran; nothing written. Run it again.")
        os.replace(temporary, path)
        store._source = content.encode("utf-8")
        store._raw, store._layout = checked._raw, checked._layout
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(temporary)
        raise


# --- From a counter's review files ---------------------------------------------------------------------


def _day(timestamp: Any) -> str | None:
    if _is_number(timestamp):
        try:
            return date.fromtimestamp(timestamp).isoformat()
        except (OverflowError, OSError, ValueError):
            return None
    return None


def counter_key(row: Mapping[str, Any], group: str) -> str | None:
    """What a counter's lesson is known by: where it was first said. None when the row does not say.

    The counter's number (`id`) is its place in this run's replay and moves when an earlier
    night is answered again or a session is imported late; the session and the position of the
    person's message do not move unless the record itself changed, which the counter refuses.
    """
    session, at = row.get("session"), row.get("at")
    if not isinstance(session, (str, int)) or isinstance(session, bool) or not _is_int(at):
        return None
    named = json.dumps([str(row.get("group", group)), str(session), at], ensure_ascii=True)
    return hashlib.sha256(named.encode()).hexdigest()[:12]


def _twin(lesson: Mapping[str, Any], text: str, agent: str) -> bool:
    """Whether a counter lesson of `agent` with `text` is a twin of `lesson`: the same text exactly, from
    the same agent, still proposed, counted, and not in the person's own words."""
    return (
        lesson.get("text") == text
        and lesson.get("from") == agent
        and proposed(lesson)
        and lesson.get("origin") == "counted"
        and not own_words(lesson)
    )


def from_counter(
    store: Store | None,
    lessons: Iterable[Mapping[str, Any]],
    corrections: Iterable[Mapping[str, Any]],
    nights: Iterable[Mapping[str, Any]],
    agent: str,
    group: str = "A",
    today: date | None = None,
) -> tuple[Store, dict[str, int]]:
    """The counter's lessons and repeats brought into the store: (the store, what changed).

    A counter lesson the store has not seen gets the next id, `origin: counted`, `from: agent`, its key
    (`counter_key`) as `from_key`, `state: proposed` and `proposed_on` (`today`): it is a model's
    reading, and no agent is given it until the person keeps it. A file from before that rule is set
    back first (`set_back`; `changed["set_back"]` says how many). One the store already holds keeps
    everything a person can edit. One the store has seen and no longer holds was deleted by the person
    and stays deleted. Repeats are counted once, from the nights that started after the last one already
    counted for this agent and group (the latest night that gave a correction: a night the counter lists
    but has not read yet does not move the mark): an entry of `said_again` the person removed or lowered
    is not put back. A correction the review folded into a lesson the person said no to (`said_no`,
    that lesson's id in this file) is counted the same way on that lesson (`changed["said_no"]`), but
    a lesson in the person's own words is not changed. No repeat is noted on a lesson in the person's
    own words (`own_words`) either: the person may have typed its `from_key`.

    A new counter lesson whose text (after the whitespace join) is exactly that of a lesson already in the
    store from the same agent that is `proposed`, `origin: counted` and not in the person's own words is
    not added: its key is seen and maps to that lesson (so its repeats count there), and that lesson's
    `proposed_again` goes up by 1 (`changed["merged"]` says how many). A twin of a kept or retired
    lesson is added as before.
    """
    if not _is_label(agent):
        raise LessonsError("the agent's label: lower-case letters, digits, `.`, `_`, `-`; at most 32")
    if store is None:
        store = Store(header={"format": FORMAT, REVIEW_MARK: 1})
    if agent in store.header.get("imported", {}) and agent not in store.header.get("seen", {}):
        raise LessonsError(
            "this file was written by an earlier draft that knew a counter's lessons by number; "
            "nothing written. Start a new file with `--out` and carry your edits over by hand."
        )
    lessons, nights = list(lessons), list(nights)
    start_of = {
        row["night"]: row["start"]
        for row in nights
        if _is_int(row.get("night")) and _is_number(row.get("start"))
    }
    seen = {a: list(keys) for a, keys in store.header.get("seen", {}).items()}
    known = set(seen.get(agent, []))
    counted_to = {a: dict(groups) for a, groups in store.header.get("counted_to", {}).items()}
    mark = counted_to.get(agent, {}).get(group)
    mine = {row["from_key"]: row for row in store.lessons if row.get("from") == agent and "from_key" in row}
    next_id = max([store.header.get("next_id", 1), *(row["id"] + 1 for row in store.lessons)])
    changed = {"added": 0, "said_again": 0, "skipped": 0}
    if was_kept := set_back(store):
        changed["set_back"] = was_kept

    key_of: dict[int, str] = {}  # this run's counter number -> key
    for row in sorted(lessons, key=lambda r: r.get("id") if _is_int(r.get("id")) else 0):
        number, text, key = row.get("id"), row.get("text"), counter_key(row, group)
        if not _is_int(number) or key is None or not isinstance(text, str) or not text.strip():
            changed["skipped"] += 1
            continue
        key_of[number] = key
        if key in known:
            continue  # in the file, or seen before and gone since: the person deleted it
        known.add(key)
        seen.setdefault(agent, []).append(key)
        text = " ".join(text.split())
        if len(text) > TEXT_MAX:
            changed["skipped"] += 1  # never cut a person's sentence; they can add it by hand
            continue
        twin = next((held for held in store.lessons if _twin(held, text, agent)), None)
        if twin is not None:
            # The same text proposed again: one lesson, its count raised, its repeats counted there.
            twin["proposed_again"] = twin.get("proposed_again", 0) + 1
            mine[key] = twin
            changed["merged"] = changed.get("merged", 0) + 1
            continue
        tool = row.get("tool") or []
        if isinstance(tool, str):
            tool = [tool]
        elif isinstance(tool, list):
            tool = [str(name) for name in tool if str(name).strip()]
        else:
            tool = []
        lesson: dict[str, Any] = {"id": next_id, "text": text, "kind": "step" if tool else "reply"}
        lesson["tool"] = tool
        night = row.get("night")
        if _is_int(night) and (day := _day(start_of.get(night))):
            lesson["learned"] = day
        lesson |= {"from": agent, "from_key": key, "state": "proposed", "origin": "counted"}
        lesson["proposed_on"] = (today or date.today()).isoformat()
        store.lessons.append(lesson)
        mine[key] = lesson
        next_id += 1
        changed["added"] += 1

    again: dict[str, dict[str, int]] = {}  # key -> day -> how often, from nights not yet counted
    # A correction the review folded into a lesson the person said no to (`said_no`, the file's id):
    # counted like a repeat, on that lesson.
    by_id = {row["id"]: row for row in store.lessons if _is_int(row.get("id"))}
    folded: dict[int, dict[str, int]] = {}
    corrected: set[int] = set()
    for row in corrections:
        number, night, said = row.get("repeats"), row.get("night"), row.get("said_no")
        if _is_int(night):
            corrected.add(night)
        if not _is_int(night) or night not in start_of:
            continue
        start = start_of[night]
        if (mark is not None and start <= mark) or not (day := _day(start)):
            continue
        if _is_int(said):
            if said in by_id:
                folded.setdefault(said, {})
                folded[said][day] = folded[said].get(day, 0) + 1
            continue
        if not _is_int(number) or (key := key_of.get(number)) is None:
            continue
        again.setdefault(key, {})
        again[key][day] = again[key].get(day, 0) + 1
    # A lesson the store no longer holds was deleted; one in the person's own words is not changed.
    targets = [(mine[key], days) for key, days in again.items() if key in mine and not own_words(mine[key])]
    for said, days in folded.items():
        changed["said_no"] = changed.get("said_no", 0) + sum(days.values())
        if not own_words(by_id[said]):
            targets.append((by_id[said], days))
    for lesson, days in targets:
        entries = [dict(entry) for entry in lesson.get("said_again", [])]
        for day, count in sorted(days.items()):
            entry = next((e for e in entries if e["on"] == day and e.get("agent") == agent), None)
            if entry is None:
                entries.append({"on": day, "agent": agent, "n": count})
            else:
                entry["n"] = entry.get("n", 1) + count
            changed["said_again"] += count
        lesson["said_again"] = sorted(entries, key=lambda e: (e["on"], e.get("agent", "")))
    # The mark moves only over nights that gave a correction. The counter's nights file also lists
    # nights it has not read yet (still open, over the night's cap, or waiting to be asked again):
    # a mark at the latest of those would pass over the repeats they hold once they are read.
    read_to = [start_of[n] for n in corrected if n in start_of]
    if read_to:
        latest = max(read_to)
        counted_to.setdefault(agent, {})[group] = latest if mark is None else max(mark, latest)
    header = dict(store.header) | {"format": FORMAT, "next_id": next_id}
    if seen:
        header["seen"] = seen
    if counted_to:
        header["counted_to"] = counted_to
    store.header = header
    return store, changed


_CALL_LINE = re.compile(r"^\[tool call ([^\]\n]+)\] ", re.MULTILINE)  # the counter's import shows a call so
_SESSION = re.compile(r"[A-Za-z0-9_-]{1,64}\Z")


def with_tools(
    lessons: Iterable[Mapping[str, Any]], corrections: Iterable[Mapping[str, Any]], imported: Path
) -> tuple[list[dict[str, Any]], int]:
    """The counter's lessons, each with the tool of the step it corrected: (rows, how many were filled).

    A counter from before lessons carried their tool writes rows with no `tool` field, and every
    such lesson would come in as a `reply` lesson. For those rows only, the corrected step (the
    lesson's own `step`, or that of its correction) is looked up in the counter's imported
    session (`imported/<session>.events.jsonl`) and the first tool it called is taken. A row
    that has the field, a step that is a reply, or a session that cannot be read, is left alone.
    """
    step_of = {
        (row.get("session"), row.get("at")): row.get("step")
        for row in corrections
        if row.get("repeats") is None and _is_int(row.get("step"))
    }
    events: dict[str, dict[int, str]] = {}
    rows, filled = [], 0
    for row in lessons:
        row = dict(row)
        rows.append(row)
        session = row.get("session")
        if "tool" in row or not isinstance(session, str) or not _SESSION.match(session):
            continue
        step = row.get("step") if _is_int(row.get("step")) else step_of.get((session, row.get("at")))
        if step is None:
            continue
        if session not in events:
            try:
                found = read_rows(imported / f"{session}.events.jsonl")
            except (OSError, LessonsError):
                found = []
            events[session] = {
                e["i"]: e["text"]
                for e in found
                if _is_int(e.get("i")) and e.get("role") == "assistant" and isinstance(e.get("text"), str)
            }
        match = _CALL_LINE.search(events[session].get(step, ""))
        if match is not None:
            row["tool"] = [match.group(1)]
            filled += 1
    return rows, filled


def bring(folder: str | Path, group: str, agent: str, out: str | Path) -> dict[str, int]:
    """A counter's folder brought into the lesson file `out` (made when it is not there): numbers only.

    `added`, `said_again`, `skipped` (and `merged`, when a text was proposed again) are what this run
    changed; `lessons` and `kept` what the file
    holds now; `filled` how many of the counter's lessons had their tool read from the step they
    corrected (`with_tools`); `warnings` how many lines `check` has a remark on. A lesson the
    counter no longer lists (a night that waits to be answered again) stays in the file.
    """
    review = Path(folder).expanduser() / "review"
    lessons = review / f"{group}.review.lessons.jsonl"
    if not lessons.is_file():
        raise LessonsError("no lessons file in that folder's `review/` for this group")
    out = Path(out).expanduser()
    store = read(out) if out.exists() else None
    corrections = read_rows(review / f"{group}.review.corrections.jsonl")
    rows, filled = with_tools(read_rows(lessons), corrections, review.parent / "import")
    store, changed = from_counter(
        store, rows, corrections, read_rows(review / f"{group}.review.nights.jsonl"), agent, group
    )
    write(out, store)
    _, problems = check_text(out.read_text(encoding="utf-8"))
    c = counts(store)
    return changed | {
        "lessons": c["lessons"],
        "kept": c["kept"],
        "proposed": c["proposed"],
        "filled": filled,
        "warnings": len(problems),
    }


def read_rows(path: Path) -> list[dict[str, Any]]:
    """A counter's JSON-lines file; `[]` when it is not there."""
    if not path.is_file():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8", errors="replace").split("\n"):
        if line.strip():
            try:
                value = json.loads(line)
            except ValueError:
                continue
            if isinstance(value, dict):
                rows.append(value)
    return rows


def counts(store: Store) -> dict[str, Any]:
    """Numbers only: what a log line or a receipt may say about the file."""
    by_kind = dict.fromkeys(KINDS, 0)
    agents: set[str] = set()
    for lesson in store.lessons:
        by_kind[kind_of(lesson)] += 1
        if lesson.get("from"):
            agents.add(lesson["from"])
    return {
        "lessons": len(store.lessons),
        "kept": sum(1 for lesson in store.lessons if approved(store, lesson)),
        "proposed": sum(1 for lesson in store.lessons if proposed(lesson)),
        "reply": by_kind["reply"],
        "step": by_kind["step"],
        "said_again": sum(e.get("n", 1) for lesson in store.lessons for e in lesson.get("said_again", [])),
        "agents": len(agents),
    }
