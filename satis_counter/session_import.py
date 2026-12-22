"""Read an agent's stored sessions (Hermes `state.db`, read-only) into events and steps.

Vendored from Satis by the add-on's build: only what the nightly counter uses. Do not edit here.
"""

import contextlib
import json
import sqlite3
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

METHOD = "session-import-v3"


#: What is read, and nothing else.
SCHEMA = {
    "sessions": ("id", "system_prompt_hash"),
    "system_prompts": ("hash", "prompt"),
    "messages": (
        "id",
        "session_id",
        "role",
        "content",
        "tool_calls",
        "timestamp",
        "compacted",
        "_compressed_summary",
    ),
}


ROLES = ("user", "assistant", "tool")


class SessionImportError(ValueError):
    """A database, calls file or output folder that cannot be used; the message says which."""


class SessionGoneError(SessionImportError):
    """The database is readable and holds no session with the id asked for."""


def _open(path: Path) -> sqlite3.Connection:
    if not Path(path).is_file():
        raise SessionImportError(f"{path}: no such database file")
    try:
        db = sqlite3.connect(f"{Path(path).resolve().as_uri()}?mode=ro", uri=True)
        db.row_factory = sqlite3.Row
        for table, columns in SCHEMA.items():
            have = {row["name"] for row in db.execute(f"PRAGMA table_info({table})")}
            if not have:
                raise SessionImportError(f"{path}: no table `{table}`")
            missing = [column for column in columns if column not in have]
            if missing:
                raise SessionImportError(f"{path}: table `{table}` lacks column `{missing[0]}`")
    except sqlite3.Error as error:
        raise SessionImportError(f"{path}: not a readable SQLite database ({error})") from None
    return db


def _tool_calls(raw: Any) -> list[tuple[str, Any]]:
    """`(name, arguments)` for each call in a stored `tool_calls` value; unreadable gives none."""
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
        found.append((function["name"], arguments))
    return found


def _render(content: str, calls: Sequence[tuple[str, Any]]) -> str:
    parts = [content] if content else []
    for name, arguments in calls:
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


def load(db_path: Path, session_ids: Sequence[str], *, label: str) -> dict[str, Any]:
    """Events, recorded cuts and the tools seen, for one session (or a chain of ids, in order).

    A chain is a session and the sessions a compaction continued it in; the system prompt is
    the first id's.
    """
    if not session_ids:
        raise SessionImportError("needs at least one session id")
    db = _open(db_path)
    try:
        events: list[dict[str, Any]] = []
        summaries: list[dict[str, Any]] = []
        tools: dict[str, dict[str, Any]] = {}
        copies = {"exact": 0, "timed": 0, "timed_other_text": 0, "original_unmarked": 0}
        for position, session_id in enumerate(session_ids):
            session = db.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()
            if session is None:
                raise SessionGoneError(f"{db_path}: no session with the id given at place {position + 1}")
            if position == 0:
                prompt = db.execute(
                    "SELECT prompt FROM system_prompts WHERE hash = ?", (session["system_prompt_hash"],)
                ).fetchone()
                events.append(
                    {"role": "system", "text": (prompt["prompt"] if prompt else "") or "", "t": None}
                )
            rows = db.execute(
                "SELECT * FROM messages WHERE session_id = ? ORDER BY id", (session_id,)
            ).fetchall()
            has_call_id = bool(rows) and "tool_call_id" in set(rows[0].keys())
            has_kind = bool(rows) and "display_kind" in set(rows[0].keys())
            # A compaction marks the older rows `compacted` and inserts, after its summary row,
            # copies of the rows it keeps. A copy carries its original's time (seen on real
            # sessions) but not always its exact text, so a row is a copy when a compacted
            # row before it has the same role and time (and tool call id, where stored), or,
            # right after a summary, the same text as a compacted row. The original of a copy
            # is not always marked `compacted` (the newest rows a cut keeps stay unmarked
            # in some sessions and are stored again after the summary), so the time is looked
            # up among every earlier row. Where a copy's text differs from its original's
            # (a tool result trimmed in place), the cut records the copy's text: it is what
            # the agent had after the cut. A person's message is the exception: two of them can
            # share one time, so a `user` row is a copy by time only when its text is equal too.
            by_text: dict[tuple[str, str, str], list[int]] = {}
            by_time: dict[tuple[Any, ...], int] = {}
            waiting: list[dict[str, Any]] = []  # summaries with no new event after them yet
            run: list[int] = []  # originals of the copies since the last new event
            run_text: dict[str, str] = {}  # the text of those copies, where it differs
            for row in rows:
                content = row["content"] if isinstance(row["content"], str) else ""
                if row["_compressed_summary"]:
                    summary = {
                        "t": None if row["timestamp"] is None else float(row["timestamp"]),
                        "text": content,
                        "before_i": None,
                        "kept_before": list(run),
                        "kept_after": [],
                        "kept_text": dict(run_text),
                    }
                    summaries.append(summary)
                    waiting.append(summary)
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
                    timed = (*timed, content)
                original = None
                if timed is not None and timed in by_time:
                    original = by_time[timed]
                    copies["timed" if events[original]["_key"] == key else "timed_other_text"] += 1
                    copies["original_unmarked"] += 0 if events[original]["_compacted"] else 1
                elif waiting:
                    # Copies come in the order of their originals, so an honest repeat of
                    # earlier words (after the last kept row) is not taken for one.
                    later = [index for index in by_text.get(key, ()) if index > (run[-1] if run else 0)]
                    if later:
                        original = later[0]
                        copies["exact"] += 1
                calls = _tool_calls(row["tool_calls"]) if row["role"] == "assistant" else []
                if original is not None:
                    run.append(original)
                    shown = _render(content, calls)
                    if events[original]["_key"] != key:
                        run_text[str(original)] = shown
                    for summary in waiting:
                        summary["kept_after"].append(original)
                        if events[original]["_key"] != key:
                            summary["kept_text"][str(original)] = shown
                    continue
                for summary in waiting:
                    summary["before_i"] = len(events)
                waiting, run, run_text = [], [], {}
                if row["compacted"]:
                    by_text.setdefault(key, []).append(len(events))
                if timed is not None:
                    by_time.setdefault(timed, len(events))
                event: dict[str, Any] = {
                    "role": row["role"],
                    "text": _render(content, calls),
                    "t": None if row["timestamp"] is None else float(row["timestamp"]),
                    "_key": key,
                    "_compacted": bool(row["compacted"]),
                }
                if has_kind and row["role"] == "user" and row["display_kind"] == "steer":
                    event["steer"] = True  # typed by the person into a running turn
                if calls:
                    event["tool"] = calls[0][0]
                    # every call with its arguments in one fixed form (`satis/routine_share.py`)
                    event["calls"] = [
                        [name, json.dumps(arguments, ensure_ascii=False, sort_keys=True)]
                        for name, arguments in calls
                    ]
                for name, arguments in calls:
                    tool = tools.setdefault(name, {"calls": 0, "arguments": {}})
                    tool["calls"] += 1
                    for argument, value in (arguments if isinstance(arguments, dict) else {}).items():
                        seen = tool["arguments"].setdefault(argument, {"n": 0, "types": []})
                        seen["n"] += 1
                        if _json_type(value) not in seen["types"]:
                            seen["types"] = sorted([*seen["types"], _json_type(value)])
                events.append(event)
    except sqlite3.Error as error:
        raise SessionImportError(f"{db_path}: cannot be read ({error})") from None
    finally:
        db.close()
    for i, event in enumerate(events):
        event.pop("_key", None)
        event.pop("_compacted", None)
        event["session"], event["i"] = label, i
    for n, cut in enumerate(summaries):
        cut.update(session=label, n=n, chars=len(cut["text"]))
    return {
        "events": events,
        "cuts": sorted(cut["before_i"] for cut in summaries if cut["before_i"] is not None),
        "summaries": summaries,
        "copies": copies,
        "tools": dict(sorted(tools.items())),
    }


def steps(
    events: Sequence[Mapping[str, Any]],
    *,
    cuts: Sequence[int] = (),
    calls: Sequence[Mapping[str, Any]] = (),
    lifetime_seconds: float = 3600.0,
    join_seconds: float = 30.0,
) -> list[dict[str, Any]]:
    """One content-free line per assistant event.

    The pause before a turn is from the last timed event before the turn's first human message
    to that message; `resume` marks the first step of a turn whose pause is longer than the
    lifetime. A call is joined to the step nearest to it in time, each call once, within
    `join_seconds`; steps left over get no call.
    """
    found: list[dict[str, Any]] = []
    before = 0  # characters of every event so far
    turn = 0
    last_t: float | None = None
    pause: float | None = None
    first_of_turn = False
    previous_role = None
    cuts_left = list(cuts)
    cut_pending = False
    working = False  # the agent has taken a step since the last message that is not a steer
    steers: list[int] = []  # steers inside a running turn that no step has followed yet
    for event in events:
        t = event.get("t")
        while cuts_left and cuts_left[0] <= event["i"]:
            cuts_left.pop(0)
            cut_pending = True
        if event["role"] == "user" and previous_role != "user":
            turn += 1
            first_of_turn = True
            pause = None if t is None or last_t is None else max(t - last_t, 0.0)
        if event["role"] == "user":
            if event.get("steer") and working:
                steers.append(event["i"])
            elif not event.get("steer"):
                working, steers = False, []
        if event["role"] == "assistant":
            step = {
                "session": event["session"],
                "i": event["i"],
                "t": t,
                "kind": "tool" if event.get("tool") else "reply",
                "tool": event.get("tool"),
                "turn": turn,
                "chars_before": before,
                "chars_out": len(event["text"]),
                "first_of_turn": first_of_turn,
                "pause_seconds": pause if first_of_turn else None,
                "resume": bool(first_of_turn and pause is not None and pause > lifetime_seconds),
                "after_cut": cut_pending,
                "call": None,
            }
            if steers:
                step["after_steer"] = steers  # the events (`i`) of the steers this step follows
            working, steers = True, []
            found.append(step)
            first_of_turn = False
            cut_pending = False
        before += len(event["text"])
        if t is not None:
            last_t = t
        previous_role = event["role"]
    _join(found, calls, join_seconds)
    return found


def _join(found: list[dict[str, Any]], calls: Sequence[Mapping[str, Any]], within: float) -> None:
    timed = [(float(call["t"]), n) for n, call in enumerate(calls) if isinstance(call.get("t"), int | float)]
    timed.sort()
    at = 0
    for step in found:
        if step["t"] is None:
            continue
        while at < len(timed) and timed[at][0] < step["t"] - within:
            at += 1
        best = None
        for candidate in range(at, len(timed)):
            if timed[candidate][0] > step["t"] + within:
                break
            if best is None or abs(timed[candidate][0] - step["t"]) < abs(timed[best][0] - step["t"]):
                best = candidate
        if best is not None:
            call = calls[timed[best][1]]
            step["call"] = {
                "n": timed[best][1],
                "model": call.get("model"),
                "usage": dict(call.get("usage") or {}),
            }
            at = best + 1


def _inside_repository(folder: Path) -> Path | None:
    for parent in [folder, *folder.parents]:
        if (parent / ".git").exists():
            return parent
    return None


def write(out: Path, label: str, loaded: Mapping[str, Any], found: Sequence[Mapping[str, Any]]) -> list[Path]:
    """Write the four files; refuses a folder inside a repository."""
    out = Path(out).resolve()
    repository = _inside_repository(out)
    if repository is not None:
        raise SessionImportError(
            f"{out} is inside a repository ({repository}); the events file holds the session's text, "
            "so choose a folder outside any repository"
        )
    out.mkdir(parents=True, exist_ok=True)
    paths = [out / f"{label}.events.jsonl", out / f"{label}.steps.jsonl", out / f"{label}.tools.json"]
    paths[0].write_text(
        "".join(json.dumps(event, ensure_ascii=False) + "\n" for event in loaded["events"]), encoding="utf-8"
    )
    paths[1].write_text("".join(json.dumps(step) + "\n" for step in found), encoding="utf-8")
    paths[2].write_text(
        json.dumps({"method": METHOD, "session": label, "tools": loaded["tools"]}, indent=2) + "\n",
        encoding="utf-8",
    )
    paths.append(out / f"{label}.cuts.jsonl")
    paths[3].write_text(
        "".join(json.dumps(cut, ensure_ascii=False) + "\n" for cut in loaded.get("summaries", ())),
        encoding="utf-8",
    )
    return paths
