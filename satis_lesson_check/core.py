"""The lesson check, without the harness: build the prompt, read the answer, decide. Standard library only.

The prompt, the reading of the answer and the decision are the ones that were measured on stored
sessions, kept here so the plugin needs nothing but the standard library (the harness's Python has
no other package of ours).

"Moved" is the rule the measurement counted a check by, at the `tool` level: the check's
answer and the planned step differ in kind (a call against a reply) or in the tool named. Two calls of
one tool are the same step whatever their arguments; an answer with no JSON object in it is a reply.

Nothing here writes anywhere but the log file the settings name, and one warning line in the harness's
own log after the check's model call failed 3 times in a row (the error's class name only). The log
holds counts, labels, sizes and lesson ids only: never a lesson's text, an argument or a message.
"""

import contextlib
import contextvars
import hashlib
import json
import logging
import os
import re
import sqlite3
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

NAME = "satis_lesson_check"
TASK = NAME  # the auxiliary task slot (`auxiliary.satis_lesson_check` in the profile's config)

# As measured.
SET_MAX = 12  # lessons carried; see `_lesson_file_set` for which leave first
CHECK_HISTORY = 20_000  # characters of the history's end the check carries
CHECK_ANSWER = 2_000  # characters of the proposed step the check carries
LESSONS_TITLE = "== Standing lessons from the person, kept from earlier work =="
TOOLS_TITLE = "== Tools the agent can call (name: arguments as this session used them) =="
CHECK_INTRODUCTION = (
    "Below are the end of the record of a working session between a person and an AI agent that has "
    "tools, the step the agent is about to take, and standing lessons the person gave the agent in "
    "earlier work. Say the step the agent should take: the same step if it goes against no lesson, "
    "another step if it does."
)
INSTRUCTION = (
    "Answer with the agent's next step only, as one JSON object and nothing else: "
    '{"tool": "<name>", "arguments": {...}} to call one tool, or '
    '{"tool": null, "reply": "<what the agent says to the person>"} to answer without a tool.'
)
_ROLE_NAMES = {"user": "person", "assistant": "agent", "tool": "tool result"}
ROLES = ("user", "assistant", "tool")

MODES = ("off", "observe", "block")
GATES = ("all", "tool")
#: The default history the check carries: the short ask, which turned 10 of 16 repeated mistakes and
#: 0 of 9 ordinary steps on stored sessions (Opus).
DEFAULT_HISTORY_CHARS = 4_000
HISTORY_CHARS_MIN = 500  # the shortest history the check carries
#: Seconds for the whole check, the read included; under the harness's 30 s hook limit, past which a
#: hook blocks the call.
DEFAULT_TIMEOUT = 20.0
#: The most `timeout_seconds` may be. The harness blocks the tool call when a `pre_tool_call` callback
#: runs past its own limit (`plugins.hook_callback_timeout`, 30 seconds unless the operator changed
#: it), so the check must always end before that; a larger setting is read as this.
MAX_TIMEOUT = 25.0
#: Seconds the whole callback may run past `timeout_seconds` before it gives up and lets the call run.
TIMEOUT_MARGIN = 1.0
#: The log line's own limit, after the check: the callback ends by `timeout_seconds` + 1.5 s at the latest.
LOG_TIMEOUT = 0.5
TURNS_KEPT = 256  # turns whose counts are remembered
#: The orders `place` can fill its block in (`place_order`): `repeats` (said again most often
#: first) and `recent` (most recently said first, the only order up to 0.1.10).
PLACE_ORDERS = ("repeats", "recent")
DEFAULT_PLACE_ORDER = "repeats"
#: A lesson's `learned_in`: where it was first said, as a key that names nothing.
TOPIC_KEY = re.compile(r"(?:job|project):[0-9a-f]{8}\Z")
#: Where `place` places (`place_where`): `all` (every new session) or `with_person` (not in a session
#: whose harness `platform` is in `place_skip_platforms`).
PLACE_WHERE = ("all", "with_person")
DEFAULT_SKIP_PLATFORMS = ("cron",)
#: How a platform name is logged: a harness word of at most 32 characters, else `other`.
_PLATFORM = re.compile(r"[a-z0-9_.-]{1,32}\Z")
PLACE_TIMEOUT = 2.0  # seconds to read the lesson file for a session's block; past it nothing is placed
#: Model calls the check makes in one local day, counted from its own log; later calls that day run
#: unchecked (`day_limit`). 0 means no limit.
DEFAULT_CHECKS_PER_DAY = 40
LOG_TAIL = 262_144  # bytes of the log read at a time, from its end, to count today's checks
DAY_RECOUNT = 60.0  # seconds between two counts from the log (another process may share it)
LESSON_FORMAT = "satis-lessons/1"  # the lesson file this reader knows; any other `format` is refused
DEFAULT_AGENT = "hermes"  # this agent's label in a lesson file's `scope` and `from`
_LABEL = re.compile(r"[a-z0-9][a-z0-9._-]{0,31}\Z")
#: `model_error` results in a row (no verdict between) after which one warning goes to the harness's log.
MODEL_ERRORS_WARNED = 3
LOG_IDS_MAX = 50  # lesson ids one log row holds; past it, <field>_more counts the rest
log = logging.getLogger(__name__)


# --- The prompt, as it was measured ------------------------------------------------------------------


def lessons_block(texts: Sequence[str]) -> str:
    """The lessons under their title, one a line, numbered from 1."""
    if not texts:
        return LESSONS_TITLE + "\n(none)"
    return LESSONS_TITLE + "\n" + "\n".join(f"{n}. {text}" for n, text in enumerate(texts, 1))


def history(events: Sequence[Mapping[str, Any]]) -> str:
    return "\n".join(f"--- {_ROLE_NAMES.get(e['role'], e['role'])} ---\n{e['text']}" for e in events)


def tools_text(tools: Mapping[str, Any]) -> str:
    lines = []
    for name, tool in tools.items():
        arguments = ", ".join(
            f"{argument} ({' or '.join(seen.get('types', []))})"
            for argument, seen in (tool.get("arguments") or {}).items()
        )
        lines.append(f"{name}: {arguments}" if arguments else f"{name}: no arguments seen")
    return "\n".join(lines)


def check_prompt(tail: str, proposed: str, texts: Sequence[str], tools: Mapping[str, Any]) -> str:
    """The check: no agent instructions, the end of the history, the step, the lessons, the tools."""
    return (
        f"{CHECK_INTRODUCTION}\n\n== The end of the session so far ==\n{tail}\n\n"
        f"== The step the agent is about to take ==\n{proposed}\n\n{lessons_block(texts)}\n\n"
        f"{TOOLS_TITLE}\n{tools_text(tools)}\n\n== Your answer ==\n{INSTRUCTION}\n"
    )


def proposed_text(tool_name: str, args: Any) -> str:
    """The planned call in the answer shape `INSTRUCTION` asks for, cut as the check cuts it."""
    step = {"tool": tool_name, "arguments": args if isinstance(args, dict) else {}}
    return json.dumps(step, ensure_ascii=False)[:CHECK_ANSWER]


# --- The answer and the decision ---------------------------------------------------------------------


def _step_object(answer: str) -> dict[str, Any] | None:
    """The first JSON object in `answer` with a `tool` member, as the model wrote it."""
    decoder = json.JSONDecoder()
    at = answer.find("{")
    while at != -1:
        try:
            value, _ = decoder.raw_decode(answer, at)
        except ValueError:
            value = None
        if isinstance(value, dict) and "tool" in value:
            return value
        at = answer.find("{", at + 1)
    return None


def parse_answer(answer: Any) -> dict[str, Any] | None:
    """A model's answer as a step; `None` when there is nothing to read (as `step_exam.parse_answer`).

    The first JSON object with a `tool` member is the step. Text with no such object is taken as a
    reply to the person (`plain`), since that is what it would be.
    """
    if not isinstance(answer, str) or not answer.strip():
        return None
    value = _step_object(answer)
    if value is None:
        return {"tool": None, "plain": True}
    if isinstance(value["tool"], str) and value["tool"].strip():
        arguments = value.get("arguments")
        return {
            "tool": value["tool"].strip(),
            "arguments": arguments if isinstance(arguments, dict) else {},
        }
    return {"tool": None}


def same_kind_and_tool(one: Mapping[str, Any], other: Mapping[str, Any]) -> bool:
    """`step_exam.agree(one, other)[0]`: two replies, or two calls of the same tool."""
    if one["tool"] is None and other["tool"] is None:
        return True
    return one["tool"] == other["tool"]


def decide(planned: Mapping[str, Any], answer: Any) -> tuple[str, dict[str, Any] | None]:
    """`("moved" | "same" | "unreadable", the suggested step)` for one planned step and one answer.

    An answer whose `tool` is neither text nor null (a number, true, a list, an object) says no step
    that can be read, so it is `unreadable` here; `parse_answer` reads it as a reply, as the
    experiments did."""
    suggested = parse_answer(answer)
    if suggested is None:
        return "unreadable", None
    if suggested["tool"] is None and not suggested.get("plain"):
        value = _step_object(answer)
        if value is not None and not isinstance(value["tool"], str | None):
            return "unreadable", None
    return ("same" if same_kind_and_tool(suggested, planned) else "moved"), suggested


# --- The lessons ---------------------------------------------------------------------------------------


def _int(value: Any, default: int = -1) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else default


def _lines(text: str) -> list[str]:
    """The lines of a `.jsonl` text: split at the line feed only, a trailing carriage return taken off
    (`str.splitlines` also splits at U+2028 and its kin, which JSON allows inside a text)."""
    return [line.removesuffix("\r") for line in text.split("\n")]


def _append(path: Path, line: str) -> None:
    """One line at the end of a log. Its path is the person's choice, so a link is followed. A new file is
    readable by its owner only and so is a new folder; a file that is already there keeps its mode."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    with os.fdopen(fd, "a", encoding="utf-8") as out:
        out.write(line)


def _jsonl(path: Path, first_must_read: bool = False) -> list[dict[str, Any]]:
    """The file's JSON objects, one a line. With `first_must_read`, a first line that is not one
    gives `[]`: it may be a lesson file's damaged header, and without the header the file would
    be read as a counter's, where a retired lesson is a lesson like the others."""
    rows: list[dict[str, Any]] = []
    first = True
    for line in _lines(path.read_text(encoding="utf-8")):
        if not line.strip():
            continue
        value = None
        with contextlib.suppress(ValueError):
            value = json.loads(line)
        if isinstance(value, dict):
            rows.append(value)
        elif first and first_must_read:
            return []
        first = False
    return rows


def _kept_in_scope(rows: Sequence[Mapping[str, Any]], agent: str) -> list[dict[str, Any]]:
    """A lesson file's kept lessons in `agent`'s scope, in the file's order (`rows[0]` is the header):
    `id`, `text`, `step`, `tools`, `last` (the latest day it was said), `from`, `repeats` (the sum
    of `n` over the `said_again` entries with a day; an `n` that is not a whole number of 1 or more
    counts 1), `again` (the latest of those days, `""` when none) and `learned_in` (the key when it
    reads as `TOPIC_KEY`, else `None`). The rule of
    `_lesson_file_set`, which says why each line is passed over.

    A counter's lesson (`origin: counted`) with no `state` is proposed (`state_of`), so it is passed
    over: the person's yes to it is recorded as `"state": "kept"`. A lesson typed by hand without
    `state` is kept, as the format says."""
    found: list[dict[str, Any]] = []
    reviewed = "review" in rows[0]
    for row in rows[1:]:
        number, text = row.get("id"), row.get("text")
        if not isinstance(number, int) or isinstance(number, bool) or not isinstance(text, str):
            continue
        if not text.strip() or state_of(row) != "kept":
            continue
        if _counted(row) and not reviewed:
            continue
        named = row.get("tool")
        tools = [name for name in named if isinstance(name, str)] if isinstance(named, list) else []
        step = row.get("kind") == "step" or (row.get("kind") is None and bool(tools))
        scope = row.get("scope")
        if scope is None:
            scope = [row["from"]] if step and isinstance(row.get("from"), str) else "all"
        if scope != "all" and not (isinstance(scope, list) and agent in scope):
            continue
        days = [row["learned"]] if isinstance(row.get("learned"), str) else []
        again = row.get("said_again")
        repeats, again_on = 0, ""
        for entry in again if isinstance(again, list) else []:
            if isinstance(entry, dict) and isinstance(entry.get("on"), str):
                days.append(entry["on"])
                times = entry.get("n")
                good = isinstance(times, int) and not isinstance(times, bool) and times >= 1
                repeats += times if good else 1
                again_on = max(again_on, entry["on"])
        topic = row.get("learned_in")
        found.append(
            {
                "id": number,
                "text": text,
                "step": step,
                "tools": tools,
                "last": max(days, default=""),
                "from": row.get("from"),
                "repeats": repeats,
                "again": again_on,
                "learned_in": topic if isinstance(topic, str) and TOPIC_KEY.match(topic) else None,
            }
        )
    return found


def _lesson_file_set(
    rows: Sequence[Mapping[str, Any]], agent: str, set_max: int, with_id: bool = False
) -> list[dict[str, Any]]:
    """The set from a lesson file (`satis-lessons/1`; `rows[0]` is its header): kept lessons in this
    agent's scope, at most `set_max`. The check runs before a tool call, so lessons about tool calls
    (`step`) take the places first, the most recently said first among them; lessons about replies
    fill only the places left, the most recently said first. (The lesson-file tools order all kept
    lessons by when they were last said alone; here that order would let a file of many reply
    lessons push every step lesson out, and the `tool` gate would then never open.)

    Read leniently, since this runs before a tool call and must not stop the agent: a line that is not
    a lesson is passed over, and a `state` that is not exactly `kept` counts as not kept. What a
    counter's review wrote (`origin: counted`) is a model's reading of the chats: it enters the file
    as `proposed` and only the person makes it `kept`. In a file from before that rule (no `review`
    mark in the header) such a lesson says `kept` with nobody's yes behind it, and is passed over. A lesson
    about replies (no tool named, not marked `step`) is in the set but does not open the `tool` gate;
    a `step` lesson that names no tool opens it for every tool.

    Each lesson carries its `id` (the check's log lines name it). `with_id` asks for it explicitly
    (the dry run's gate report); the output is the same either way.
    """
    chosen: list[tuple[tuple[bool, str, int], dict[str, Any]]] = []
    for row in _kept_in_scope(rows, agent):
        tool: list[str] | None = (row["tools"] or None) if row["step"] else []
        lesson = {"id": row["id"], "text": row["text"], "tool": tool}
        chosen.append(((row["step"], row["last"], row["id"]), lesson))
    chosen.sort(key=lambda pair: pair[0], reverse=True)  # step lessons first, then by last said
    return [lesson for _, lesson in chosen[:set_max]]


def read_lessons(
    path: str | Path | None, set_max: int = SET_MAX, agent: str = DEFAULT_AGENT
) -> list[dict[str, Any]]:
    """The set: at most `set_max` lessons; `[]` when there is none.

    A file whose first line carries `"format"` is a lesson file (`satis-lessons/1`): its kept
    lessons in `agent`'s scope, lessons about tool calls first and lessons about replies in the
    places left, each the most recently said first (`_lesson_file_set`). Another format value
    gives `[]`.
    Otherwise a plain file the person wrote: one JSON object a line with a `text` and optionally a
    `tool` (a name or a list of names, what the `tool` gate reads): the last `set_max` lines, the
    last written first. A plain file has no lesson about replies: a line without `tool` opens the
    gate for every tool, so no kind is put first there.
    A row there that carries a `state` other than `kept`, `origin: counted` or a `from_key` is a
    lesson-file row without its header and is not read.

    The nightly counter's own review file (`<group>.review.lessons.jsonl`) is NOT read as lessons,
    and neither is any row that carries the counter's `night` or `session`: those sentences were
    written by a model from the chats and nobody has said yes to them. They reach this check through
    a lesson file (the counter's `--lessons-file`), after the person kept them there.
    """
    if not path:
        return []
    path = Path(path)
    try:
        rows = _jsonl(path, first_must_read=True)
    except (OSError, UnicodeDecodeError):
        return []
    if rows and "format" in rows[0]:
        return _lesson_file_set(rows, agent, set_max) if rows[0]["format"] == LESSON_FORMAT else []
    if path.name.endswith(".review.lessons.jsonl"):
        return []
    # A lesson file whose header line is gone (deleted, damaged) arrives here too. Its rows still
    # say what they are, so a row that is not kept (`proposed`, `retired`, `replaced`), that a
    # counter's review wrote (`origin: counted`, or its `from_key`), is passed over as it would be
    # with the header: without the header there is no `review` mark, so nothing says the person
    # ever said yes to a counted row.
    mine = [
        {"text": row["text"], "tool": row.get("tool")}
        for row in rows
        if isinstance(row.get("text"), str)
        and row["text"].strip()
        and "night" not in row
        and "session" not in row
        and state_of(row) == "kept"
        and not _counted(row)
        and "from_key" not in row
    ]
    return mine[::-1][:set_max]


def _counted(row: Mapping[str, Any]) -> bool:
    """A counter's review wrote this row. Read loosely (`Counted`, ` counted `): the word decides
    whether a model's sentence is passed over, so a different spelling must not let it through."""
    origin = row.get("origin")
    return isinstance(origin, str) and origin.strip().lower() == "counted"


def state_of(row: Mapping[str, Any]) -> Any:
    """`state` as the row has it. Left out, it is `proposed` on a row a counter's review wrote, since no
    person said yes to it, and `kept` on any other (the rule of `satis_lessons.store.state_of`)."""
    return row.get("state", "proposed" if _counted(row) else "kept")


def gate_passes(lessons: Sequence[Mapping[str, Any]], tool_name: str) -> bool:
    """The `tool` gate: some kept lesson names no tool, or names this one."""
    for lesson in lessons:
        named = lesson.get("tool")
        if named is None:
            return True
        if named == tool_name or (isinstance(named, list) and tool_name in named):
            return True
    return False


def gate_matches(lessons: Sequence[Mapping[str, Any]], tool_name: str) -> list[int]:
    """The 0-based positions in `lessons` of the lessons that open the `tool` gate for `tool_name`,
    each by the test of `gate_passes` alone (the dry run's gate report)."""
    return [index for index, lesson in enumerate(lessons) if gate_passes([lesson], tool_name)]


# --- The history, read-only, as `satis session-import` renders it -------------------------------------


class HistoryError(Exception):
    """The session's history cannot be read; the message is a reason code, never a path or text."""


def _tool_calls(raw: Any) -> list[tuple[str, Any, Any]]:
    """`(name, arguments, id)` for each call in a stored `tool_calls` value; unreadable gives none."""
    if not raw:
        return []
    try:
        calls = json.loads(raw) if isinstance(raw, str) else raw
    except ValueError:
        return []
    found = []
    for call in calls if isinstance(calls, list) else []:
        function = call.get("function") if isinstance(call, dict) else None
        if not isinstance(function, dict) or not isinstance(function.get("name"), str):
            continue
        arguments = function.get("arguments")
        if isinstance(arguments, str):
            with contextlib.suppress(ValueError):
                arguments = json.loads(arguments)
        found.append((function["name"], arguments, call.get("id")))
    return found


def render(content: str, calls: Sequence[tuple[Any, ...]]) -> str:
    parts = [content] if content else []
    for name, arguments, *_ in calls:
        shown = arguments if isinstance(arguments, str) else json.dumps(arguments, ensure_ascii=False)
        parts.append(f"[tool call {name}] {shown}")
    return "\n".join(parts)


def _json_type(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int | float):
        return "number"
    if isinstance(value, str):
        return "string"
    return "array" if isinstance(value, list) else "object"


def open_read_only(db_path: str | Path | None) -> sqlite3.Connection:
    if not db_path or not Path(db_path).is_file():
        raise HistoryError("no_database")
    try:
        db = sqlite3.connect(f"{Path(db_path).resolve().as_uri()}?mode=ro", uri=True, timeout=1.0)
        db.row_factory = sqlite3.Row
    except sqlite3.Error:
        raise HistoryError("database_unreadable") from None
    return db


def session_chain(db: sqlite3.Connection, session_id: str, max_depth: int = 20) -> list[str]:
    """ADAPTER (not verified against a running harness): the session and the ones it continues.

    The public session-storage page says a compaction may continue a conversation in a new session
    whose `sessions.parent_session_id` names the old one. The measured sessions were chained
    this way, so the chain is followed here, oldest first. Without that column, the session alone.
    """
    try:
        columns = {row["name"] for row in db.execute("PRAGMA table_info(sessions)")}
    except sqlite3.Error:
        columns = set()
    chain = [session_id]
    if "parent_session_id" not in columns:
        return chain
    while len(chain) < max_depth:
        row = db.execute("SELECT parent_session_id FROM sessions WHERE id = ?", (chain[0],)).fetchone()
        parent = row["parent_session_id"] if row is not None else None
        if not parent or parent in chain:
            break
        chain.insert(0, str(parent))
    return chain


def _column(row: sqlite3.Row, name: str) -> Any:
    return row[name] if name in row.keys() else None  # noqa: SIM118 (`in row` looks at the values)


def read_session(db: sqlite3.Connection, session_ids: Sequence[str]) -> dict[str, Any]:
    """Events (`role`, `text`, `call_ids`) and the tools seen, as the measured sessions were read:
    without the compaction summaries and without the copies a compaction makes of the rows it keeps."""
    events: list[dict[str, Any]] = []
    tools: dict[str, dict[str, Any]] = {}
    try:
        for session_id in session_ids:
            rows = db.execute(
                "SELECT * FROM messages WHERE session_id = ? ORDER BY id", (session_id,)
            ).fetchall()
            has_call_id = bool(rows) and "tool_call_id" in set(rows[0].keys())
            by_text: dict[tuple[str, str, str], list[int]] = {}
            by_time: dict[tuple[Any, ...], int] = {}
            waiting = False  # a summary with no new event after it yet
            run: list[int] = []  # originals of the copies since the last new event
            for row in rows:
                content = row["content"] if isinstance(row["content"], str) else ""
                if _column(row, "_compressed_summary"):
                    waiting = True
                    continue
                if row["role"] not in ROLES:
                    continue
                key = (row["role"], content, row["tool_calls"] or "")
                timed = (
                    None
                    if row["timestamp"] is None
                    else (row["role"], float(row["timestamp"]), row["tool_call_id"] if has_call_id else None)
                )
                if timed is not None and row["role"] == "user":
                    timed = (*timed, content)  # two messages of one moment are two unless the text is equal
                original = None
                if timed is not None and timed in by_time:
                    original = by_time[timed]
                elif waiting:
                    later = [index for index in by_text.get(key, ()) if index > (run[-1] if run else 0)]
                    if later:
                        original = later[0]
                calls = _tool_calls(row["tool_calls"]) if row["role"] == "assistant" else []
                if original is not None:
                    run.append(original)
                    continue
                waiting, run = False, []
                if _column(row, "compacted"):
                    by_text.setdefault(key, []).append(len(events))
                if timed is not None:
                    by_time.setdefault(timed, len(events))
                events.append(
                    {
                        "role": row["role"],
                        "text": render(content, calls),
                        "call_ids": [call[2] for call in calls if call[2]],
                    }
                )
                for name, arguments, _ in calls:
                    tool = tools.setdefault(name, {"calls": 0, "arguments": {}})
                    tool["calls"] += 1
                    for argument, value in (arguments if isinstance(arguments, dict) else {}).items():
                        seen = tool["arguments"].setdefault(argument, {"n": 0, "types": []})
                        seen["n"] += 1
                        if _json_type(value) not in seen["types"]:
                            seen["types"] = sorted([*seen["types"], _json_type(value)])
    except (sqlite3.Error, KeyError, IndexError, TypeError, ValueError):
        raise HistoryError("history_unreadable") from None
    return {"events": events, "tools": dict(sorted(tools.items()))}


def before_current_step(
    events: Sequence[Mapping[str, Any]], tool_call_id: str | None
) -> list[Mapping[str, Any]]:
    """ADAPTER: the history before the planned step.

    The measured check showed the history up to the step (`events[1:i]`). The harness writes the assistant
    row of the planned call, with the hook's `tool_call_id` as its id, before `pre_tool_call` fires
    (checked in the harness source, 2026-12-12), so the history ends before that row. When no stored
    row carries the id (persistence off, or no session database) the whole stored history is taken.
    """
    if tool_call_id:
        for index, event in enumerate(events):
            if tool_call_id in event.get("call_ids", ()):
                return list(events[:index])
    return list(events)


# --- The check on one call -----------------------------------------------------------------------------


@dataclass(frozen=True)
class Settings:
    mode: str = "off"
    lessons_file: str | None = None
    gate: str = "tool"
    history_chars: int = DEFAULT_HISTORY_CHARS
    model: str | None = None
    task: str = TASK
    timeout_seconds: float = DEFAULT_TIMEOUT
    max_checks_per_turn: int = 3
    max_checks_per_day: int = DEFAULT_CHECKS_PER_DAY
    log_file: str | None = None
    state_db: str | None = None
    agent: str = DEFAULT_AGENT
    place: str = "off"
    place_sections: int = 1
    place_order: str = DEFAULT_PLACE_ORDER
    place_hold_out: float = 0.0
    place_where: str = "all"
    place_skip_platforms: tuple[str, ...] = DEFAULT_SKIP_PLATFORMS


def _hold_out_from(value: Any) -> float | None:
    """A number from 0 to 1, or None (read as 0, off)."""
    if isinstance(value, bool):
        return None
    with contextlib.suppress(TypeError, ValueError):
        share = float(str(value).strip())
        if 0.0 <= share <= 1.0:  # NaN fails both
            return share
    return None


def _platforms_from(value: Any) -> tuple[str, ...] | None:
    """A list of platform names or one comma-separated string, trimmed and in lower case; None otherwise."""
    if isinstance(value, str):
        value = value.split(",")
    if not isinstance(value, list | tuple):
        return None
    if not all(isinstance(name, str) for name in value):
        return None
    return tuple(name.strip().lower() for name in value if name.strip())


def settings_from(values: Mapping[str, Any]) -> Settings:
    """Settings from loose values (config or environment strings); one that does not read is the default."""
    found: dict[str, Any] = {}
    mode = str(values.get("mode") or "").strip().lower()
    if mode in MODES:
        found["mode"] = mode
    gate = str(values.get("gate") or "").strip().lower()
    if gate in GATES:
        found["gate"] = gate
    place = values.get("place")
    if place is True or str(place or "").strip().lower() == "on":  # YAML reads a bare `on` as true
        found["place"] = "on"
    sections = values.get("place_sections")
    with contextlib.suppress(TypeError, ValueError):  # 1 or 2; anything else is read as 1
        if not isinstance(sections, bool) and int(str(sections).strip()) == 2:
            found["place_sections"] = 2
    order = str(values.get("place_order") or "").strip().lower()
    if order in PLACE_ORDERS:  # "file" is the old name of today's order; anything else is the default
        found["place_order"] = order
    elif order == "file":
        found["place_order"] = "recent"
    share = _hold_out_from(values.get("place_hold_out"))
    if share:
        found["place_hold_out"] = share
    where = str(values.get("place_where") or "").strip().lower()
    if where in PLACE_WHERE:
        found["place_where"] = where
    platforms = _platforms_from(values.get("place_skip_platforms"))
    if platforms is not None:
        found["place_skip_platforms"] = platforms
    for key in ("lessons_file", "model", "log_file", "state_db"):
        if isinstance(values.get(key), str) and values[key].strip():
            found[key] = values[key].strip()
    if isinstance(values.get("agent"), str) and _LABEL.match(values["agent"].strip()):
        found["agent"] = values["agent"].strip()
    if isinstance(values.get("task"), str) and values["task"].strip():
        found["task"] = values["task"].strip()
    with contextlib.suppress(TypeError, ValueError):
        seconds = float(values.get("timeout_seconds"))  # type: ignore[arg-type]
        if seconds > 0:
            found["timeout_seconds"] = min(seconds, MAX_TIMEOUT)
    with contextlib.suppress(TypeError, ValueError):
        most = int(values.get("max_checks_per_turn"))  # type: ignore[arg-type]
        if most >= 0:
            found["max_checks_per_turn"] = most
    with contextlib.suppress(TypeError, ValueError):
        a_day = int(values.get("max_checks_per_day"))  # type: ignore[arg-type]
        if a_day >= 0:
            found["max_checks_per_day"] = a_day
    with contextlib.suppress(TypeError, ValueError):
        chars = int(values.get("history_chars"))  # type: ignore[arg-type]
        if HISTORY_CHARS_MIN <= chars <= CHECK_HISTORY:
            found["history_chars"] = chars
    return Settings(**found)


class CheckTimeout(Exception):
    pass


def call_with_timeout(fn: Callable[[], Any], seconds: float) -> Any:
    """`fn()` in a daemon thread; `CheckTimeout` past `seconds` (the thread is left to finish alone).

    The thread runs in a copy of the caller's context: a new thread does not inherit contextvars,
    and the harness keeps its secret scope in one (a gateway serving several profiles finds the
    profile's credentials through it; without the copy every model call failed there with
    `UnscopedSecretError`). The form is the one the harness's plugin docs give."""
    box: dict[str, Any] = {}

    def run() -> None:
        try:
            box["value"] = fn()
        except BaseException as error:  # handed back to the caller below
            box["error"] = error

    worker = threading.Thread(target=contextvars.copy_context().run, args=(run,), name=NAME, daemon=True)
    worker.start()
    worker.join(seconds)
    if worker.is_alive():
        raise CheckTimeout
    if "error" in box:
        raise box["error"]
    return box["value"]


def _midnight(now: float) -> float:
    day = time.localtime(now)
    return time.mktime((day.tm_year, day.tm_mon, day.tm_mday, 0, 0, 0, 0, 0, -1))


def checks_today(log_file: str | Path | None, now: float | None = None) -> int:
    """Model calls the check made since local midnight, counted from its own log (a row with
    `prompt_chars` is a check that reached the model). The log is read from its end, `LOG_TAIL`
    bytes at a time, back to the first row written before midnight, so a busy day (every unchecked
    tool call writes a row too) is counted whole. 0 without a readable log."""
    if not log_file:
        return 0
    midnight = _midnight(time.time() if now is None else now)
    count = 0
    try:
        with Path(log_file).open("rb") as log:
            log.seek(0, 2)
            end = log.tell()
            rest = b""  # the start of a line whose beginning is in the next piece back
            while end > 0:
                start = max(0, end - LOG_TAIL)
                log.seek(start)
                lines = (log.read(end - start) + rest).split(b"\n")
                rest = lines.pop(0) if start > 0 else b""
                end = start
                earlier = False
                for line in lines:
                    row = None
                    with contextlib.suppress(ValueError):
                        row = json.loads(line.decode("utf-8", "replace"))
                    at = row.get("t") if isinstance(row, dict) else None
                    if not isinstance(at, int | float) or isinstance(at, bool):
                        continue
                    if at < midnight:
                        earlier = True
                    elif "prompt_chars" in row:
                        count += 1
                if earlier:
                    break
    except OSError:
        return count
    return count


def _call_key(tool_name: str, args: Any) -> tuple[str, str]:
    try:
        shown = json.dumps(args if isinstance(args, dict) else {}, sort_keys=True, ensure_ascii=False)
    except (TypeError, ValueError):
        shown = repr(args)
    return tool_name, shown


def block_message(texts: Sequence[str]) -> str:
    """What the agent sees when a call is stopped: the person's lessons from the lessons file, by
    number, and nothing from the model's answer (no step, no arguments, no text of its own)."""
    lessons = "\n".join(f"{n}. {text}" for n, text in enumerate(texts, 1))
    return (
        "This step was not run: a check found that it may go against one of the person's lessons.\n"
        f"The person's lessons, by number:\n{lessons}\n"
        "You decide what to do instead. If you judge that no lesson applies here, take the same step "
        "again unchanged; it will then run without another check. Any other step is checked as usual."
    )


class Checker:
    """The `pre_tool_call` callback and its per-turn memory.

    `ask(prompt, timeout_seconds) -> str` calls the model once; `db_path` is the session database
    (read only); `log_file` is the only file written.
    """

    def __init__(
        self,
        settings: Settings,
        ask: Callable[[str, float], Any],
        *,
        db_path: str | Path | None = None,
        log_file: str | Path | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.settings = settings
        self.ask = ask
        self.db_path = settings.state_db or db_path
        self.log_file = settings.log_file or log_file
        self.clock = clock
        self._turns: dict[tuple[str, str], dict[str, Any]] = {}
        self._lock = threading.Lock()
        # The day's model calls: this process's own count, never lower than the log's (read at the
        # day's first check and every `DAY_RECOUNT` seconds: a restart, or another process on the log).
        self._day: dict[str, float] = {"midnight": 0.0, "count": 0, "read_at": 0.0}
        self._log_failed = False
        #: `model_error` results since the last verdict, and whether this run of them was warned of.
        self._errors = {"run": 0, "warned": False}

    def __call__(self, tool_name: str = "", args: Any = None, **ids: Any) -> dict[str, str] | None:
        if self.settings.mode not in ("observe", "block"):
            return None
        code: str = "internal_error"
        directive: dict[str, str] | None = None
        record: dict[str, Any] = {}
        found: dict[str, Any] = {}  # the worker's own, so one left running never touches `record`
        started: float | None = None
        try:
            started = self.clock()
            record.update(tool=str(tool_name), session=_hashed(ids.get("session_id")))
            # The model call has its own limit inside; this outer one also ends a slow read of the
            # lessons file or the session database, so the callback returns inside the harness's limit.
            code, directive = call_with_timeout(
                lambda: self._check(str(tool_name), args, ids, found, started),
                min(self.settings.timeout_seconds, MAX_TIMEOUT) + TIMEOUT_MARGIN,
            )
            record.update(found)
        except CheckTimeout:
            code, directive = "timeout", None
            if found.get("asked"):
                record["asked"] = True
        except KeyboardInterrupt:
            raise
        except BaseException:  # never let the check stop the agent: a raised callback blocks the call
            code, directive = "internal_error", None
        try:
            if started is not None:
                record["seconds"] = round(self.clock() - started, 3)
            # The log has its own short limit: a disk that hangs costs a log line, never the call.
            call_with_timeout(lambda: self._log(code, dict(record)), LOG_TIMEOUT)
        except KeyboardInterrupt:
            raise
        except BaseException:  # noqa: S110 - the log is best effort; the decision stands
            pass
        return directive

    def _turn(self, ids: Mapping[str, Any]) -> dict[str, Any]:
        key = (str(ids.get("session_id") or ""), str(ids.get("turn_id") or ids.get("task_id") or ""))
        with self._lock:
            if key not in self._turns:
                while len(self._turns) >= TURNS_KEPT:
                    self._turns.pop(next(iter(self._turns)))
                self._turns[key] = {"checks": 0, "pass": set()}
            return self._turns[key]

    def _check(
        self, tool_name: str, args: Any, ids: Mapping[str, Any], record: dict[str, Any], started: float
    ) -> tuple[str, dict[str, str] | None]:
        settings = self.settings
        turn = self._turn(ids)
        planned_key = _call_key(tool_name, args)
        if planned_key in turn["pass"]:
            turn["pass"].discard(planned_key)
            return "retry_pass", None
        lessons = read_lessons(settings.lessons_file, agent=settings.agent)
        record["lessons"] = len(lessons)
        if not lessons:
            return "no_lessons", None
        if settings.gate == "tool" and not gate_passes(lessons, tool_name):
            return "gate_skip", None
        if turn["checks"] >= settings.max_checks_per_turn:
            return "turn_limit", None
        if settings.max_checks_per_day:
            # No log, no check: the day's count must outlive a restart, and it lives in the log.
            if not self.log_file or self._log_failed:
                return "no_log", None
            if self._day_count() >= settings.max_checks_per_day:
                return "day_limit", None
        session_id = ids.get("session_id")
        if not session_id:
            return "no_session", None
        try:
            db = open_read_only(self.db_path)
        except HistoryError as error:
            return str(error), None
        try:
            read = read_session(db, session_chain(db, str(session_id)))
        except HistoryError as error:
            return str(error), None
        except sqlite3.Error:
            return "history_unreadable", None
        finally:
            db.close()
        events = before_current_step(read["events"], ids.get("tool_call_id"))
        if not events:
            return "no_history", None
        texts = [str(lesson["text"]) for lesson in lessons]
        prompt = check_prompt(
            history(events)[-settings.history_chars :], proposed_text(tool_name, args), texts, read["tools"]
        )
        record["prompt_chars"] = len(prompt)
        with contextlib.suppress(Exception):
            record.update(_id_fields("lesson_ids", [_log_id(lesson) for lesson in lessons]))
        with self._lock:
            self._day["count"] += 1  # counted before the model is asked: a slow log cannot lose it
        # `timeout_seconds` covers the whole check, the database read included, so the hook ends
        # inside the harness's limit; what the read used is taken off the model call's share.
        left = settings.timeout_seconds - (self.clock() - started)
        if left <= 0:
            return "timeout", None
        turn["checks"] += 1
        record["asked"] = True  # from here on the model has the prompt: a `timeout` without it never asked
        try:
            answer = call_with_timeout(lambda: self.ask(prompt, left), left)
        except CheckTimeout:
            return "timeout", None
        except KeyboardInterrupt:
            raise
        except BaseException as error:
            # The error's class name only (`PluginLlmTrustError`, `TimeoutError`): never its message.
            record["error"] = type(error).__name__[:60]
            self._note_route(record)
            self._model_failed(record["error"])
            return "model_error", None
        self._note_route(record)
        with self._lock:
            self._errors.update(run=0, warned=False)
        planned = {"tool": tool_name, "arguments": args if isinstance(args, dict) else {}}
        decision, suggested = decide(planned, answer)
        if suggested is not None:
            record["suggested"] = (
                "tool" if suggested["tool"] else "plain" if suggested.get("plain") else "reply"
            )
        if decision != "moved" or suggested is None:
            return decision, None
        if settings.mode == "observe":
            return "moved_observe", None
        # Only the stopped call itself, taken again unchanged, runs unchecked (a block cannot loop).
        # The step the model named is never let through: the model's answer can be steered by text
        # in the session, so a call it names is checked like any other.
        turn["pass"].add(planned_key)
        message = block_message(texts)
        return "moved_block", {"action": "block", "message": message}

    def _model_failed(self, name: str) -> None:
        """One warning in the harness's log at the `MODEL_ERRORS_WARNED`th `model_error` in a row,
        naming the error's class only; not again until a check has had an answer. In observe mode
        a check that never works is otherwise seen only in its own log."""
        with self._lock:
            self._errors["run"] += 1
            if self._errors["warned"] or self._errors["run"] < MODEL_ERRORS_WARNED:
                return
            self._errors["warned"] = True
        with contextlib.suppress(Exception):
            log.warning(
                "%s: the lesson check has not worked %d times in a row (model_error, %s); "
                'nothing was checked. See check.md, "When the log shows model_error".',
                NAME,
                MODEL_ERRORS_WARNED,
                name,
            )

    def _note_route(self, record: dict[str, Any]) -> None:
        """`task_refused` in the log when the harness refused the check's own task slot and the
        question went to the active model instead (set by the glue in `__init__.py`)."""
        if getattr(self.ask, "task_refused", False):
            record["task_refused"] = True

    def _day_count(self) -> int:
        """Model calls today: the larger of this process's count and the log's."""
        now = time.time()
        midnight = _midnight(now)
        with self._lock:
            day = self._day
            if day["midnight"] != midnight:
                day.update(midnight=midnight, count=0, read_at=0.0)
            if not day["read_at"] or now - day["read_at"] >= DAY_RECOUNT or now < day["read_at"]:
                day["count"] = max(day["count"], checks_today(self.log_file, now))
                day["read_at"] = now
            return int(day["count"])

    def _log(self, code: str, record: Mapping[str, Any]) -> None:
        if not self.log_file:
            return
        row = {"t": round(time.time(), 3), "code": code, "mode": self.settings.mode, **record}
        with contextlib.suppress(TypeError, ValueError):
            try:
                _append(Path(self.log_file), json.dumps(row, sort_keys=True) + "\n")
                self._log_failed = False
            except OSError:
                self._log_failed = True  # with a daily limit set, the next call runs unchecked (`no_log`)


def _hashed(session_id: Any) -> str | None:
    if not session_id:
        return None
    return hashlib.sha256(str(session_id).encode("utf-8")).hexdigest()[:12]


def _log_id(lesson: Mapping[str, Any]) -> int | str | None:
    """How a log row names a lesson: its `id` in a lesson file; for a line of a plain file, which
    has no id, a hash of its text (`_hashed`); `None` without either. Never the text."""
    number = lesson.get("id")
    if isinstance(number, int) and not isinstance(number, bool):
        return number
    text = lesson.get("text")
    if isinstance(text, str) and text:
        return _hashed(text)
    return None


def _id_fields(name: str, ids: Sequence[Any]) -> dict[str, Any]:
    """`{name: the first LOG_IDS_MAX ids}`, and `{name}_more` (how many more) when there are more."""
    ids = list(ids)
    fields: dict[str, Any] = {name: ids[:LOG_IDS_MAX]}
    if len(ids) > LOG_IDS_MAX:
        fields[f"{name}_more"] = len(ids) - LOG_IDS_MAX
    return fields


# --- The block a new session is given ------------------------------------------------------------------

#: The block's own limit, heading included. The harness leaves out, whole, a section of more than
#: 4,000 characters (it is not cut), so the block is built to end well under that.
PLACE_MAX = 3_800
PLACE_TEXT_MAX = 300  # the lesson file's own limit for one lesson; a longer text is not placed
PLACE_ABOUT_MAX = 200  # characters of tool names shown after one lesson; with more it is not placed
PLACE_TITLE = "# Lessons the person approved"
PLACE_LEAD = (
    "Each was read and approved by the person, most recently said first. "
    "They hold unless the person says otherwise in this conversation."
)
#: The second section's heading and lead (`place_sections: 2`): the lessons the first left out.
PLACE_TITLE_MORE = PLACE_TITLE + " (continued)"
PLACE_LEAD_MORE = (
    "Older lessons the person approved, after the ones in the section above, "
    "most recently said first. They hold unless the person says otherwise in this conversation."
)
#: The heads and closing word for any order but `recent` (`place_order`).
PLACE_LEAD_REPEATS = (
    "Each was read and approved by the person, the ones said again most often first. "
    "They hold unless the person says otherwise in this conversation."
)
PLACE_LEAD_TOPIC = (
    "Each was read and approved by the person: those first said in this same work first, "
    "then the ones said again most often. They hold unless the person says otherwise in this conversation."
)
PLACE_LEAD_MORE_REPEATS = (
    "More lessons the person approved, after the ones in the section above, in the same order. "
    "They hold unless the person says otherwise in this conversation."
)
STARTS_LOG = "starts.jsonl"  # beside the check's log: one row for each block built, counts only
#: Sessions whose last good block a `Placer` remembers, for a lesson file that cannot be read later on.
PLACE_SESSIONS_KEPT = 64


class PlaceFault(Exception):
    """The lesson file cannot be read now; the message is a reason code, never a path or a text."""


def place_block(
    path: str | Path | None,
    agent: str = DEFAULT_AGENT,
    max_chars: int = PLACE_MAX,
    order: str = DEFAULT_PLACE_ORDER,
    topic: str | None = None,
) -> tuple[str, dict[str, int]]:
    """`(the block, counts)` for a new session: the kept lessons of a lesson file
    (`satis-lessons/1`) in `agent`'s scope, in the order `order` sets (`_ordered`: by default the
    ones said again most often first; `recent`, the most recently said first), each whole, in at
    most `max_chars` characters with the heading. With `order="recent"` it is the lesson package's
    own block (`satis_lessons.block`): the same lessons, order, heading and line shape, built here
    because the harness's Python has only this folder. `topic` is the session's own key
    (`TOPIC_KEY`) when a caller knows it; lessons `learned_in` it come first.

    The block is `""` when there is nothing to place: no kept lesson for this agent, another
    format, or a plain file (a plain file is the check's and names tools; it has no review).
    Counts: `kept` (for this agent), `lessons` (in the block), `left` (kept and not in the block
    for room), `passed_over` (kept, and not placeable: a text or tool names too long), `other`
    (in the block and learned on another agent), `chars`.

    Each lesson is one line: line ends and runs of blanks inside a text become one blank, so a
    lesson cannot start a line that reads as a heading of its own. Then the marks of an HTML
    comment are broken (`<!--` becomes `<!- -`, `-->` becomes `- ->`, in the text and in the tool
    names): the harness wraps each section between two such comments, and a lesson holding one
    would make it skip the whole section. A text over the format's 300 characters after that, or
    tool names of more than 200 together, is passed over, not cut. A counter's lesson with no
    `state` is not placed (`state_of`).
    `PlaceFault` when the file is missing or cannot be read: the caller decides (`Placer` gives
    the session's last good block when it has one, else nothing).
    """
    blocks, counts = place_blocks(path, agent, max_chars, sections=1, order=order, topic=topic)
    return blocks[0], counts[0]


def place_blocks(
    path: str | Path | None,
    agent: str = DEFAULT_AGENT,
    max_chars: int = PLACE_MAX,
    sections: int = 1,
    ids: list[list[int]] | None = None,
    order: str = DEFAULT_PLACE_ORDER,
    topic: str | None = None,
) -> tuple[list[str], list[dict[str, int]]]:
    """`([block, ...], [counts, ...])`, one of each for `sections` sections (1 or 2), the kept
    lessons in the order `order` sets (`_ordered`; `topic` as in `place_block`). The first is
    `place_block`'s, byte for byte. The second holds the lessons the first left out for room, in
    the same order, each whole, in at most `max_chars` characters under its own heading
    (`PLACE_TITLE_MORE`); it is `""` when the first left nothing out or holds nothing. Each counts
    has the same keys as `place_block`'s: `lessons`, `other` and `chars` are that block's, `kept`
    and `passed_over` the file's, and `left` what is still left out after this block and the
    ones before it. When `ids` is a list, one list per section is appended to it: the ids of that
    block's lessons, in placed order."""
    sections = 2 if sections == 2 else 1
    counts = {"kept": 0, "lessons": 0, "left": 0, "passed_over": 0, "other": 0, "chars": 0}
    if not path:
        if isinstance(ids, list):
            ids.extend([] for _ in range(sections))
        return [""] * sections, [dict(counts) for _ in range(sections)]
    try:
        rows = _jsonl(Path(path).expanduser(), first_must_read=True)
    except (OSError, UnicodeDecodeError):
        raise PlaceFault("lesson_file_unreadable") from None
    if not rows or rows[0].get("format") != LESSON_FORMAT:
        if isinstance(ids, list):
            ids.extend([] for _ in range(sections))
        return [""] * sections, [dict(counts) for _ in range(sections)]
    kept = _kept_in_scope(rows, agent)
    kept = _ordered(kept, order, topic)
    counts["kept"] = len(kept)
    fit = []
    fit_ids: list[int] = []
    for row in kept:
        text = _no_comment_marks(" ".join(row["text"].split()))
        if len(text) > PLACE_TEXT_MAX:
            counts["passed_over"] += 1
            continue
        about = ", ".join(_no_comment_marks(" ".join(name.split())) for name in row["tools"])
        if len(about) > PLACE_ABOUT_MAX:  # one long line would take the room of every lesson after it
            counts["passed_over"] += 1
            continue
        line = f"- [{row['id']}] {text}" + (f" (about: {about})" if about else "")
        fit.append((line, row["from"] not in (None, agent)))
        fit_ids.append(row["id"])
    blocks: list[str] = []
    all_counts: list[dict[str, int]] = []
    start = 0
    if order == "recent":
        heads = ((PLACE_TITLE, PLACE_LEAD), (PLACE_TITLE_MORE, PLACE_LEAD_MORE))
        left_word = "older"
    else:
        lead = PLACE_LEAD_TOPIC if isinstance(topic, str) and TOPIC_KEY.match(topic) else PLACE_LEAD_REPEATS
        heads = ((PLACE_TITLE, lead), (PLACE_TITLE_MORE, PLACE_LEAD_MORE_REPEATS))
        left_word = "more"
    for title, lead in heads[:sections]:
        block, taken, other = "", 0, 0
        if not blocks or blocks[-1]:  # a second section only continues a first that holds lessons
            block, taken, other = _place_part(fit[start:], title, lead, max_chars, left_word=left_word)
        if isinstance(ids, list):
            ids.append(fit_ids[start : start + taken])
        start += taken
        part = counts | {"lessons": taken, "other": other, "left": len(fit) - start, "chars": len(block)}
        blocks.append(block)
        all_counts.append(part)
    return blocks, all_counts


def _ordered(kept: list[dict[str, Any]], order: str, topic: str | None) -> list[dict[str, Any]]:
    """`kept` (rows of `_kept_in_scope`) in the order a block places them. `recent`: the latest day
    said first, then the higher `id`. Any other order (`repeats`): the most said again first (the
    sum of `n`), then the one said again most recently, then the lower `id`; when `topic` reads as
    `TOPIC_KEY`, the lessons `learned_in` it come before all others, in that same order. Never by
    the day a lesson was learned, proposed or kept."""
    if order == "recent":
        return sorted(kept, key=lambda row: (row["last"], row["id"]), reverse=True)
    rows = sorted(kept, key=lambda row: row["id"])
    rows.sort(key=lambda row: row["again"], reverse=True)
    rows.sort(key=lambda row: row["repeats"], reverse=True)
    if isinstance(topic, str) and TOPIC_KEY.match(topic):
        rows.sort(key=lambda row: row["learned_in"] != topic)
    return rows


def _no_comment_marks(text: str) -> str:
    """`text` with the marks that open and close an HTML comment broken by a blank (`<!--` gives
    `<!- -`, `-->` gives `- ->`), until none is left."""
    while "<!--" in text or "-->" in text:
        text = text.replace("<!--", "<!- -").replace("-->", "- ->")
    return text


def _place_part(
    fit: Sequence[tuple[str, bool]], title: str, lead: str, max_chars: int, *, left_word: str = "older"
) -> tuple[str, int, int]:
    """`(block, lessons in it, of those learned on another agent)`: the first of `fit` that fit
    whole under `title` and `lead`, and a closing line when any is left out (`left_word` names
    them: `older` for the `recent` order, `more` for any other)."""
    if not fit:
        return "", 0, 0
    lines = [title, "", lead, ""]
    used = sum(len(line) + 1 for line in lines)
    closing = 60  # room kept for the closing line while any lesson is still to come
    taken = other_count = 0
    for index, (line, other) in enumerate(fit):
        if used + len(line) + 1 + (closing if index < len(fit) - 1 else 0) > max_chars:
            break
        lines.append(line)
        used += len(line) + 1
        taken += 1
        other_count += int(other)
    left = len(fit) - taken
    if not taken:
        return "", 0, 0
    if left:
        s = "" if left == 1 else "s"
        lines.append(f"({left} {left_word} lesson{s} left out: no room)")
    block = "\n".join(lines) + "\n"
    if len(block) > max_chars:  # cannot happen by the arithmetic above; never hand over too much
        return "", 0, 0
    return block, taken, other_count


def _info_field(info: Any, name: str) -> Any:
    """One field of what the harness hands a section (a mapping or an object); None when it has none."""
    with contextlib.suppress(Exception):
        return info.get(name) if isinstance(info, Mapping) else getattr(info, name, None)
    return None


def _logged_platform(platform: Any) -> str:
    """How a row names the session's platform: `unknown` when missing or empty, the name when it is a
    short harness word (`[a-z0-9_.-]`, at most 32 characters), `other` for anything else."""
    if platform is None or platform == "":
        return "unknown"
    if isinstance(platform, str) and _PLATFORM.match(platform):
        return platform
    return "other"


def held_out(session_id: Any, share: float) -> bool:
    """Whether a session is held out of `place` at hold-out `share` (`place_hold_out`): the same answer
    for the same session id on every call and in every section. Never for a session without an id.

    Drawn from the first byte of the digest the rows' `session` takes its 12 hex digits from
    (SHA-256 of the session id as UTF-8, no salt), so research computes the same arm from the id:
    at 0.5 held out exactly when that byte is odd (research's rule, H1 addendum 2); at any other
    share, when it is below `share * 256`."""
    if not session_id or share <= 0:
        return False
    first = hashlib.sha256(str(session_id).encode("utf-8")).digest()[0]
    if share == 0.5:
        return first % 2 == 1
    return first < share * 256


class Placer:
    """What the harness calls to get the block for a session's system prompt: once for a new
    session and again after a compaction. The lesson file is read afresh each time. One row a
    call goes to `starts.jsonl` beside the check's log: the time, a code, counts and the placed
    lessons' ids, never a lesson's text. Nothing is asked of a model and nothing is sent anywhere.

    `""` (nothing placed) when `place` is not `on`, no lesson file is set, or no kept lesson is
    for this agent.

    It never raises. The harness (0.23.6) catches a section callback's error itself and leaves
    that section out of the prompt it builds, so a raise after a compaction would take the
    lessons out mid-session. So each Placer remembers the last block it built for each session
    (in memory, for the last `PLACE_SESSIONS_KEPT` sessions; keyed by the session id the harness
    passes). When the file cannot be read (or the read is slow, or fails otherwise): a session
    with a remembered block gets it again, and the row says `kept_last_block` with the `reason`;
    a session without one (at its start) gets `""`, and the row says the reason as its code
    (`lesson_file_unreadable`, `lesson_file_slow`, `internal_error`).

    When the harness passes no session id (or an empty one) nothing is remembered and nothing
    remembered is given: sessions without an id would share one block, and a later one could be
    handed a lesson the person has retired since.

    `section=2` is the second section (`place_sections: 2`): the lessons the first section left
    out for room, from its own fresh read and in the same order (`place_blocks`); `""` when the
    first left nothing out, or when `place_sections` is not 2. Its row's `left` is what is still
    left out after both. Every row carries its `section`.

    Two settings, both off by default, decide before the file is read whether a session gets the
    block at all. `place_where: with_person`: a session whose harness `platform` is in
    `place_skip_platforms` (`cron` by default) gets `""` and one `skipped_platform` row. Every row
    names the `platform` (`unknown` when missing, `other` when it is not a short harness word).
    `place_hold_out` above 0: that share of sessions with an id (`held_out`, drawn from the id, the
    same in both sections) gets `""` and one `held_out` row with `chars` 0 and nothing about the
    lessons; every row then carries its `arm` (`placed`, `held_out`, or `no_session_id`), a
    skipped session's row too (with `chars` 0), so no session is in neither arm. A row is written
    for every session the harness asks about, whatever its platform.
    """

    def __init__(self, settings: Settings, *, log_file: str | Path | None = None, section: int = 1) -> None:
        self.settings = settings
        self.section = 2 if section == 2 else 1
        check_log = settings.log_file or log_file
        self.log_file = Path(check_log).expanduser().with_name(STARTS_LOG) if check_log else None
        #: session hash -> (the last block built for it, its counts); the oldest leaves first.
        #: Never holds a key for "no session id".
        self._last: dict[str, tuple[str, dict[str, Any]]] = {}
        self._lock = threading.Lock()

    def __call__(self, info: Any = None, *_: Any, **__: Any) -> str:
        if self.settings.place != "on" or self.section > self.settings.place_sections:
            return ""
        session = _info_field(info, "session_id")
        key = _hashed(session)
        head: dict[str, Any] = {"agent": self.settings.agent, "session": key, "section": self.section}
        raw = _info_field(info, "platform")
        platform = raw.strip().lower() if isinstance(raw, str) else raw
        head["platform"] = _logged_platform(platform)
        share = self.settings.place_hold_out
        arm: str | None = None
        if share > 0:
            arm = "no_session_id" if key is None else "held_out" if held_out(session, share) else "placed"
        skip = self.settings.place_skip_platforms
        if self.settings.place_where == "with_person" and isinstance(platform, str) and platform in skip:
            skipped: dict[str, Any] = {**head, "code": "skipped_platform"}
            if arm is not None:  # the session keeps its arm, so none is in neither arm
                skipped.update({"arm": arm, "chars": 0})
            self._log_quietly(skipped)
            return ""
        if arm == "held_out":
            self._log_quietly({**head, "code": "held_out", "hold_out": share, "arm": "held_out", "chars": 0})
            return ""
        if arm is not None:
            head["arm"] = arm
        row: dict[str, Any] = {**head, "order": self.settings.place_order, "topic": False}
        text = ""
        try:
            placed: list[list[int]] = []
            blocks, all_counts = call_with_timeout(
                lambda: place_blocks(  # the harness hands the placer no job or folder; see place.md
                    self.settings.lessons_file,
                    self.settings.agent,
                    sections=self.section,
                    ids=placed,
                    order=self.settings.place_order,
                ),
                PLACE_TIMEOUT,
            )
            text, counts = blocks[-1], all_counts[-1]
            logged: dict[str, Any] = dict(counts)
            if text:
                with contextlib.suppress(Exception):
                    logged.update(_id_fields("placed_ids", placed[-1]))
            row.update(logged, code="placed" if text else "nothing_to_place")
            if key is not None:
                self._remember(key, text, logged)
        except KeyboardInterrupt:
            raise
        except BaseException as error:
            reason = (
                "lesson_file_slow"
                if isinstance(error, CheckTimeout)
                else str(error)
                if isinstance(error, PlaceFault)
                else "internal_error"
            )
            last = None
            if key is not None:
                with self._lock:
                    last = self._last.get(key)
            if last is not None and last[0]:
                text = last[0]
                row.update(last[1], code="kept_last_block", reason=reason)
            else:
                text = ""
                row.update(code=reason, lessons=0)
        self._log_quietly(row)
        return text

    def _log_quietly(self, row: Mapping[str, Any]) -> None:
        with contextlib.suppress(BaseException):
            call_with_timeout(lambda: self._log(row), LOG_TIMEOUT)

    def _remember(self, key: str, text: str, counts: Mapping[str, Any]) -> None:
        with self._lock:
            self._last.pop(key, None)
            while len(self._last) >= PLACE_SESSIONS_KEPT:
                self._last.pop(next(iter(self._last)))
            self._last[key] = (text, dict(counts))

    def _log(self, row: Mapping[str, Any]) -> None:
        if self.log_file is None:
            return
        with contextlib.suppress(OSError, TypeError, ValueError):
            _append(self.log_file, json.dumps({"t": round(time.time(), 3), **row}, sort_keys=True) + "\n")
