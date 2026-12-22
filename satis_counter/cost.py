"""What the agent itself cost, by class of call: a runs file made from the agent's own record.

    python3.12 -m satis_counter.cost --dir ~/agent-counter [--state-db ~/.hermes/state.db] [--log FILE ...]

It reads only: the agent's database (opened read-only) and its log, `logs/agent.log*` beside the
database (or the files given with `--log`). It calls no model. It writes two files into
`<dir>/cost/`: `runs.jsonl`, one line per run with counts and labels (class, model, calls, token
counts, the day; for a scheduled job its name), and `coverage.json` (the days the log covers, what
could not be read, and which database the folder counts: a salted hash of its full path, never the
path; a folder that counts another database is refused). No message, prompt or reply is written:
the only text read is a scheduled run's last reply, tested in memory for the agent's "nothing to
report" marker. The weekly receipt (`python3.12 -m satis_counter.receipt`) reads
these files; give it `--prices FILE` for money, else it shows tokens. After writing them, `cost`
prints the receipt's own cost section for the `--days` (default 7) days before `--until` (default:
today), then one line a day; it needs no key and no finished night.

How a run is classed, from the session's `source`: `cron` is "scheduled", `kanban` and
`subagent` are "sub-agent", `oneshot` is "oneshot", every other source is "interactive"
(a person's chats on any channel; `coverage.json` lists the sources counted so). The agent's own
side calls (background reviews, cache refreshes, titles, summaries) are "auxiliary: <task>", the task as
the agent recorded it: the file stays on your machine, and a page prints a task it does not know as
"other".

What a line is: a session's model calls on one model on one day, from the log's `API call`
lines (a chat that runs for days is one line a day; a scheduled run is kept whole on the day of
its first call). A scheduled run that called the model and ended with the marker has outcome
"nothing". A run with no stored reply has no outcome. A background review is one line per logged
review, "nothing" when it saved nothing.
Other auxiliary rows come from the database, which holds no time for them: they take the day
their session started. The agent's own session total holds the plain calls and the cache
refreshes; every other auxiliary line is marked as not in it. Each line carries its session's
mark (a 12-character hash of the session's id, never the id) and an auxiliary line its session's
class; the line that holds a session's first call carries that call's fresh input, cache read and
cache write (`first_call`), when the log still holds the session's start. Lines written by an
earlier version have none of these, and every reader takes them as not in the record.

**A second agent: `--reader claude-code --projects FOLDER [FOLDER ...]`** (the folders the
nightly counter is given, by name or by a pattern you type; none is read by default; `--dir` is
that agent's counter folder). A line is a session's model calls on one model on one day, from the
usage each answer recorded in the session file. Three classes: "session" (the session's own
calls), "scripted" (the same for a session a script started with `claude -p` or the SDK: the
files mark it `entrypoint: sdk-cli`; the nightly counter leaves such sessions out, the cost
keeps them) and "sub-agent" (helper agents the session started). A helper's calls stored
inside the session file are always counted. Helper
agents' own files beside it are not opened unless you add `--helper-usage`, which takes from them
the token counts, the model's name and the time, nothing else; without it `coverage.json` and
the printed line say how many such files were left out, and the cost is then too low by their
calls. The files hold no result for a run, so no line has an outcome. Lines of a session whose
file is gone are kept from earlier runs.

The log is the only place a call's time and model are written, and logs rotate: the file covers
the days the log still holds. Run it nightly to keep more (it keeps the lines of days the log
no longer covers, and of the log's first day when an earlier run read more of it). A day of which
calls may be missing is named in `coverage.json` under `gaps`: the log had rotated past a part of it,
or a line of the record did not read. A voice turn is a turn of the conversation: it is counted from
the log, and from the database only when the log holds no call of its session.
"""

from __future__ import annotations

import sys

if __name__ == "__main__" and sys.version_info < (3, 11):
    # Any Python 3 reads this far, so an old `python3` gets one line and no traceback
    # (everything below needs 3.11 or later).
    sys.stderr.write(
        "satis_counter.cost: not run: Python %d.%d; this command needs 3.11 or later "  # noqa: UP031
        "(run it as `/full/path/to/pythonX.Y -m satis_counter.cost ...` with a newer Python)\n"
        % sys.version_info[:2]
    )
    sys.exit(2)

import argparse
import collections
import contextlib
import functools
import glob
import hashlib
import json
import os
import re
import secrets
import sqlite3
import time
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

#: What a recorded number or time may be, for every reader of the counter: a token count above MOST_TOKENS
#: or a number of more than MOST_DIGITS digits in a log line does not read, and a time outside these years
#: is no time.
MOST_TOKENS = 10**15
MOST_DIGITS = 18
FIRST_YEAR, LAST_YEAR = 2000, 2100
_FROM, _BEFORE = (datetime(year, 1, 1, tzinfo=UTC).timestamp() for year in (FIRST_YEAR, LAST_YEAR + 1))

CLASS_BY_SOURCE = {
    "cron": "scheduled",
    "kanban": "sub-agent",
    "subagent": "sub-agent",
    "oneshot": "oneshot",
}
CHATS = "interactive"
#: The harness's documented mark, and the words that mean the same only as the whole reply (`silent`).
SILENT_MARK = "[SILENT]"
SILENT = {SILENT_MARK, "SILENT", "NO_REPLY", "NO REPLY"}
#: The database's tasks that are turns of the conversation ("" is the plain turn), for this reader and
#: the token page's: never an auxiliary call.
CONVERSATION_TASKS = ("", "voice_chat")
VOICE_TASKS = tuple(task for task in CONVERSATION_TASKS if task)
#: The harness's session total holds the task-less rows and these tasks' rows.
IN_TOTAL = ("cache_warm",)
#: The words for the side-call rows' kinds on the count line; any other task is "other" (a task name
#: from the database is never printed).
AUX_WORDS = {
    "background_review": "background review",
    "cache_warm": "cache refresh",
    "compression": "summary",
    "title_generation": "title",
}

CALL = re.compile(
    r"^(\d{4}-\d\d-\d\d) \d\d:\d\d:\d\d,\d+ INFO \[([^\]]*)\] agent\.conversation_loop: API call #(\d+): "
    r"model=(\S+) provider=\S+ in=(\d+) out=(\d+) total=\d+ latency=[\d.]+s"
    r"(?: cache=(\d+)/\d+ \(\d+%\))?(?: write=(\d+))?"
)
REVIEW_DONE = re.compile(
    r"^(\S+ \S+) INFO (?:\[([^\]]*)\] )?agent\.background_review: Background review complete: "
    r"thread=\S+ calls=(\d+) in=(\d+) out=(\d+) cache_read=(\d+) result=(\S+)"
)
REVIEW_TURN = re.compile(
    r"^(\S+ \S+) INFO \[[^\]]*\] agent\.turn_context: conversation turn: session=(\S+) model=(\S+) "
)
REVIEW_PROMPT = "msg='Review the conversation above"


NO_CALL_YET = "the agent has made no model call yet: nothing to count"
NO_CALL_LINE = (
    "the log holds no `API call` line this reads: either the agent made no model call in these logs, "
    "or its version writes them another way"
)
ONLY_FAILED_CALLS = (
    "the log holds {count} failed model call attempt{s} (API call failed, {first} to {last}) and no "
    "successful call: the cost record counts only calls that succeeded"
)
#: A failed call attempt as the harness logs it (the line's day, nothing of its tail).
FAILED_CALL = re.compile(r"^(\d{4}-\d\d-\d\d) \d\d:\d\d:\d\d,.*?API call failed \(attempt")


def number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def too_many(*counts: Any) -> bool:
    """Whether one of these recorded counts is a finite number too large to be a count of tokens."""
    return any(number(v) and v > MOST_TOKENS and v != float("inf") for v in counts)


def read_time(value: Any) -> float | None:
    """A recorded time in seconds, or None: no number, or outside the years a time can be of."""
    return float(value) if number(value) and _FROM <= value < _BEFORE else None


@functools.lru_cache(maxsize=4096)
def read_day(text: str) -> bool:
    """Whether the text starts with a day (YYYY-MM-DD) of the calendar and of those years."""
    try:
        return FIRST_YEAR <= date.fromisoformat(text[:10]).year <= LAST_YEAR
    except ValueError:
        return False


def _log_counts(*texts: str | None) -> list[int] | None:
    """The numbers of a log line (None is 0), or None when one of them is too large to read."""
    if any(len(text or "") > MOST_DIGITS for text in texts):
        return None
    counts = [int(text or 0) for text in texts]
    return None if too_many(*counts) else counts


def file_lines(path: Path, errors: str = "strict") -> list[str]:
    """The lines of a `.jsonl` file: split at the line feed only, a trailing carriage return taken off.
    (`str.splitlines` also splits at U+2028 and its kin, which JSON allows inside a text.)"""
    with open(path, encoding="utf-8", errors=errors, newline="\n") as lines:
        return [line.removesuffix("\n").removesuffix("\r") for line in lines]


def job_name(title: Any) -> str:
    """A scheduled job's name: its session's title before " · "; "(no name)" without a title in text."""
    return (title if isinstance(title, str) else "").split(" · ")[0].strip() or "(no name)"


def made_a_call(db_path: Path) -> bool | None:
    """Whether the database holds a session with a model call: True, False, or None when it does not
    say (no column that counts calls or tokens, or it cannot be read). Counts only; no text is read."""
    try:
        db = sqlite3.connect(f"{Path(db_path).resolve().as_uri()}?mode=ro", uri=True)
    except sqlite3.Error:
        return None
    try:
        said = False
        for table in ("sessions", "session_model_usage"):
            have = _columns(db, table)
            counted = [c for c in ("api_call_count", "input_tokens", "output_tokens") if c in have]
            if not counted:
                continue
            said = True
            where = " OR ".join(f"coalesce({c}, 0) > 0" for c in counted)
            if db.execute(f"SELECT 1 FROM {table} WHERE {where} LIMIT 1").fetchone():  # noqa: S608
                return True
        if {"role"} <= _columns(db, "messages"):
            said = True
            if db.execute("SELECT 1 FROM messages WHERE role = 'assistant' LIMIT 1").fetchone():
                return True
        return False if said else None
    except sqlite3.Error:
        return None
    finally:
        db.close()


def own_folder(folder: Path) -> Path:
    """Make the counter's --dir readable by you only (0o700) when this makes it; a folder that is
    already there is left as it is."""
    folder = Path(folder).expanduser()
    if not folder.exists():
        os.makedirs(folder, mode=0o700, exist_ok=True)
        os.chmod(folder, 0o700)
    return folder


def replace_file(tmp: Path, path: Path, text: str, mode: int = 0o600) -> None:
    """Write one of our files whole, readable by you only: first under the temporary name `tmp`, which then
    takes the place of `path`. What a stopped run left at that name is removed (the entry itself, never the
    file a link points to). A write that fails leaves `path` as it was; the OSError is the caller's."""
    data = text.encode("utf-8")
    with contextlib.suppress(FileNotFoundError):
        os.unlink(tmp)
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), mode)
    try:
        with os.fdopen(fd, "wb") as out:
            os.fchmod(out.fileno(), mode)
            out.write(data)
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


class CostError(ValueError):
    """The record cannot be read as expected; the message says what is missing, never a path's content."""


def parse_log(logs: list[Path]) -> tuple[list[dict[str, Any]], list[dict[str, Any]], int]:
    """The model calls, the finished background reviews with a session (each with the model of the
    review turn it follows), and the number of reviews logged without a session."""
    calls, seen, turns, done = [], set(), [], []
    for path in logs:
        with open(path, errors="replace") as lines:
            for line in lines:
                if "API call #" in line:
                    m = CALL.match(line)
                    if not m:
                        continue
                    day, sid, n, model, inp, out, cr, w = m.groups()
                    counts = _log_counts(n, inp, out, cr, w)
                    if counts is None or not read_day(day):
                        continue
                    key = (line[:23], sid, n, inp, out)
                    if key in seen:  # rotated logs can overlap
                        continue
                    seen.add(key)
                    calls.append(
                        {"day": day, "sid": sid, "model": model, "prompt": counts[1]}
                        | {"out": counts[2], "cr": counts[3], "w": counts[4]}
                        | {"ts": line[:23], "n": counts[0]}
                    )
                elif REVIEW_PROMPT in line:
                    m = REVIEW_TURN.match(line)
                    if m:
                        turns.append({"ts": m[1], "sid": m[2], "model": m[3]})
                elif "Background review complete" in line:
                    m = REVIEW_DONE.match(line)
                    counts = _log_counts(*m.group(3, 4, 5, 6)) if m and read_day(m[1]) else None
                    if m and counts is not None and (m[1], m[2]) not in seen:
                        seen.add((m[1], m[2]))
                        done.append(
                            {"ts": m[1], "sid": m[2], "calls": counts[0], "input": counts[1]}
                            | {"output": counts[2], "cache_read": counts[3], "result": m[7]}
                        )
    # The files are read newest first: a run that a rotation cut in two starts in the older one.
    calls.sort(key=lambda c: (c["ts"], c["n"]))
    turns.sort(key=lambda t: t["ts"])
    used: set[int] = set()
    for review in sorted(done, key=lambda d: d["ts"]):
        open_turns = [
            i
            for i, t in enumerate(turns)
            if i not in used and t["ts"] <= review["ts"] and t["sid"] == review["sid"]
        ]
        review["model"] = turns[open_turns[-1]]["model"] if open_turns else None
        used.update(open_turns[-1:])
    return calls, [r for r in done if r["sid"]], sum(1 for r in done if not r["sid"])


STAMP = re.compile(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d,\d+")


def log_begins(logs: list[Path]) -> str | None:
    """The earliest time a line of the logs starts with, whatever the line says (None: none does)."""
    begins = []
    for path in logs:
        with open(path, errors="replace") as lines:
            found = next((m[0] for line in lines if (m := STAMP.match(line))), None)
            if found:
                begins.append(found)
    return min(begins, default=None)


def silent(text: str | None) -> bool:
    """Whether a reply is the "nothing to report" mark. `[SILENT]` alone, as the first line or as its own
    last line (the harness's documented rule); the unbracketed words only when they are the whole reply:
    at an edge of a longer reply they are not documented, and may be the reply's own words."""
    if text is None:
        return True
    if text.strip().upper() in SILENT:
        return True
    lines = [line.strip().upper() for line in text.strip().splitlines() if line.strip()]
    return bool(lines and SILENT_MARK in (lines[0], lines[-1]))


def share(total: int, weights: list[int]) -> list[int]:
    """`total` split by `weights` in whole numbers that sum to `total` (largest remainder)."""
    whole = sum(weights)
    if not whole:
        return [total] + [0] * (len(weights) - 1) if weights else []
    exact = [total * w / whole for w in weights]
    parts = [int(x) for x in exact]
    for i in sorted(range(len(weights)), key=lambda i: -(exact[i] - parts[i]))[: total - sum(parts)]:
        parts[i] += 1
    return parts


def _day(started: Any) -> str | None:
    """The local day of a session's `started_at` (seconds, or text a date can be read from)."""
    if (t := read_time(started)) is not None:
        return datetime.fromtimestamp(t).date().isoformat()
    if isinstance(started, str) and re.match(r"\d{4}-\d\d-\d\d", started) and read_day(started):
        return started[:10]
    return None


def _text(value: Any) -> str | None:
    return value if isinstance(value, str) else None


def _columns(db: sqlite3.Connection, table: str) -> set[str]:
    return {row[1] for row in db.execute(f"PRAGMA table_info({table})")}


def _usage(inp: int, cw: int, cr: int, out: int) -> dict[str, int]:
    return {"input": inp, "cache_write": cw, "cache_read": cr, "output": out}


def _failed_attempts(logs: list[Path]) -> list[str]:
    """The day of each failed call attempt line in the logs (only the day is kept)."""
    days = []
    for path in logs:
        with open(path, errors="replace") as lines:
            for line in lines:
                if "API call failed (attempt" in line:
                    m = FAILED_CALL.match(line)
                    if m:
                        days.append(m[1])
    return days


def make_runs(
    db_path: Path, logs: list[Path], from_home: bool = False
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """The runs and what they cover (`from_home`: `logs` is what the home's logs folder holds, no --log
    given). Raises `CostError` when the record is not the shape it reads."""
    if not Path(db_path).is_file():
        raise CostError("no agent database at --state-db")
    logs = [Path(p) for p in logs if Path(p).is_file()]
    if not logs:
        raise CostError(
            "no agent log file found in the home's logs folder (a new agent may not have one yet; give "
            "--log FILE ...)"
            if from_home
            else "no agent log file found (give --log FILE ...)"
        )
    calls, reviews, reviews_without_session = parse_log(logs)
    if not calls:
        failed = _failed_attempts(logs)
        if failed:
            raise CostError(
                ONLY_FAILED_CALLS.format(
                    count=len(failed), s="" if len(failed) == 1 else "s", first=min(failed), last=max(failed)
                )
            )
        if made_a_call(db_path) is False:
            raise CostError(NO_CALL_YET)
        raise CostError(NO_CALL_LINE)
    try:
        db = sqlite3.connect(f"{Path(db_path).resolve().as_uri()}?mode=ro", uri=True)
    except sqlite3.Error:  # build 56 (L6c): one line, not a traceback
        raise CostError("the agent's database cannot be read") from None
    try:
        have = _columns(db, "sessions")
        if not {"id", "source"} <= have:
            raise CostError("the database has no `sessions` table with `id` and `source`")
        wanted = [c if c in have else f"NULL AS {c}" for c in ("title", "model", "started_at")]
        sessions = {
            r[0]: {"source": _text(r[1]), "job": job_name(r[2]), "model": _text(r[3]), "day": _day(r[4])}
            for r in db.execute(f"SELECT id, source, {', '.join(wanted)} FROM sessions")  # noqa: S608
            if isinstance(r[0], str)
        }
        last_reply: dict[str, str] = {}
        if {"session_id", "role", "content"} <= _columns(db, "messages"):
            for sid, content in db.execute(
                "SELECT m.session_id, m.content FROM messages m JOIN sessions s ON s.id = m.session_id "
                "WHERE m.role = 'assistant' AND s.source = 'cron' ORDER BY m.session_id, m.id"
            ):
                if isinstance(content, str) and content.strip():
                    last_reply[sid] = content
        usage_columns = _columns(db, "session_model_usage")
        aux_rows = []
        if {
            "session_id",
            "task",
            "model",
            "api_call_count",
            "input_tokens",
            "output_tokens",
        } <= usage_columns:
            reads = [
                c if c in usage_columns else f"0 AS {c}" for c in ("cache_read_tokens", "cache_write_tokens")
            ]
            aux_rows = db.execute(
                "SELECT session_id, task, model, api_call_count, input_tokens, output_tokens, "  # noqa: S608
                f"{', '.join(reads)} FROM session_model_usage WHERE coalesce(task, '') != ''"
            ).fetchall()
    except sqlite3.Error as error:
        raise CostError(f"the database cannot be read ({type(error).__name__})") from None
    finally:
        db.close()

    def kind_of(sid: str) -> str:
        return CLASS_BY_SOURCE.get(sessions[sid]["source"], CHATS)

    # Sessions: the log's calls by session, model and day; a scheduled run whole on its first day.
    by_key: dict[tuple[str, str, str], list[int]] = collections.defaultdict(lambda: [0] * 6)
    first_day: dict[str, str] = {}
    unknown = set()
    #: sid -> (the session's earliest logged call, the key of the line it is counted in)
    first: dict[str, tuple[dict[str, Any], tuple[str, str, str]]] = {}
    for c in calls:
        sid = c["sid"]
        if sid not in sessions:
            unknown.add(sid)
            continue
        first_day.setdefault(sid, c["day"])
        day = first_day[sid] if kind_of(sid) in ("scheduled", "oneshot") else c["day"]
        if sid not in first or (c["ts"], c["n"]) < (first[sid][0]["ts"], first[sid][0]["n"]):
            first[sid] = (c, (sid, c["model"], day))
        a = by_key[(sid, c["model"], day)]
        a[0] += 1
        a[1] += max(c["prompt"] - c["cr"] - c["w"], 0)
        a[2] += c["w"]
        a[3] += c["cr"]
        a[4] += c["out"]
        a[5] = max(a[5], c["prompt"])
    days = sorted({c["day"] for c in calls})
    # A session's first call, when the log still holds it: its earliest logged call, numbered 1, on
    # the day the session started (a session whose start the log no longer holds gets none).
    first_line = {
        key: {"input": max(c["prompt"] - c["cr"] - c["w"], 0), "cache_read": c["cr"], "cache_write": c["w"]}
        for sid, (c, key) in first.items()
        if c["n"] == 1 and sessions[sid]["day"] in (None, c["day"])
    }
    rows: list[dict[str, Any]] = []
    for (sid, model, day), (n, inp, cw, cr, out, largest) in sorted(by_key.items()):
        kind = kind_of(sid)
        row = {"class": kind, "model": model, "day": day, "calls": n, "usage": _usage(inp, cw, cr, out)}
        row |= {"largest_prompt": largest, "in_harness_total": True, "session": _key(sid)}
        if (sid, model, day) in first_line:
            row["first_call"] = first_line[(sid, model, day)]
        if kind == "scheduled":
            row["job"] = sessions[sid]["job"]
            if sid in last_reply:
                row["outcome"] = "nothing" if silent(last_reply[sid]) else "work"
        rows.append(row)
    called = {sid for sid, _model, _day in by_key}
    # A voice turn is in the log as any other call. Its row in the database is read only for a session
    # the log holds no call of: then it is that session's own calls, on the day the session started.
    spoken = [r for r in aux_rows if r[1] in VOICE_TASKS]
    aux_rows = [r for r in aux_rows if r[1] not in VOICE_TASKS]
    voice: dict[tuple[str, str], list[int]] = collections.defaultdict(lambda: [0] * 5)
    not_read = 0
    for sid, _task, model, *counts in spoken:
        s = sessions.get(sid)
        if sid in called or s is None or not s["day"] or not days[0] <= s["day"] <= days[-1]:
            continue
        counts = [0 if value is None else value for value in counts]
        if too_many(*counts) or not all(isinstance(v, int) for v in counts):
            not_read += 1
            continue
        for i, value in enumerate(counts):
            voice[(sid, _text(model) or "")][i] += value
    for (sid, model), (n, inp, out, cr, cw) in sorted(voice.items()):
        row = {"class": kind_of(sid), "model": model or None, "day": sessions[sid]["day"], "calls": n}
        row |= {"usage": _usage(inp, cw, cr, out), "session": _key(sid)}
        rows.append(row | ({"job": sessions[sid]["job"]} if row["class"] == "scheduled" else {}))
    called_or_spoke = called | {sid for sid, _model in voice}
    for sid, s in sessions.items():
        # A session that called no model, inside the days the log covers: a run, at no cost.
        if sid not in called_or_spoke and s["day"] and days[0] <= s["day"] <= days[-1]:
            row = {"class": kind_of(sid), "model": s["model"], "day": s["day"], "calls": 0}
            row |= {"usage": _usage(0, 0, 0, 0), "in_harness_total": True, "session": _key(sid)}
            if row["class"] == "scheduled":
                row["job"] = s["job"]
            rows.append(row)

    # Auxiliary calls. Background reviews one line per logged review; the rest one per database row.
    aux: dict[tuple[str, str, str], list[int]] = collections.defaultdict(lambda: [0] * 5)
    for sid, task, model, *counts in aux_rows:
        counts = [0 if value is None else value for value in counts]
        if not isinstance(sid, str) or too_many(*counts) or not all(isinstance(v, int) for v in counts):
            not_read += 1
            continue
        a = aux[(sid, _text(task) or "(no name)", _text(model) or "")]
        for i, value in enumerate(counts):
            a[i] += value
    by_row: dict[tuple[str, str, str], list[dict[str, Any]]] = collections.defaultdict(list)
    for r in reviews:
        model = r["model"]
        if model is None or (r["sid"], "background_review", model) not in aux:
            rows_of = [k for k in aux if k[0] == r["sid"] and k[1] == "background_review"]
            model = rows_of[0][2] if len(rows_of) == 1 else model
        by_row[(r["sid"], "background_review", model or "")].append(r)

    def inside(sid: str) -> dict[str, str]:
        """The session an auxiliary line belongs to: its mark, and its class when the database has it."""
        return {"session": _key(sid)} | ({"session_class": kind_of(sid)} if sid in sessions else {})

    mismatched = from_database = 0
    by_task: dict[str, int] = {}
    for key, (n, inp, out, cr, cw) in sorted(aux.items()):
        sid, task, model = key
        kind = f"auxiliary: {task}"
        counted = task in IN_TOTAL
        logged = by_row.pop(key, None) if task == "background_review" else None
        if logged:
            sums = [sum(r[f] for r in logged) for f in ("calls", "input", "output", "cache_read")]
            mismatched += [n, inp, out, cr] != sums
            # When the log no longer holds all of a row's reviews, only their part of its writes.
            if sums[0] < n:
                cw = round(cw * sums[0] / n)
            for r, w in zip(logged, share(cw, [r["calls"] for r in logged]), strict=True):
                rows.append(
                    {"class": kind, "model": model or None, "day": r["ts"][:10], "calls": r["calls"]}
                    | {"usage": _usage(r["input"], w, r["cache_read"], r["output"])}
                    | {"outcome": "nothing" if r["result"] == "none" else "work", "in_harness_total": counted}
                    | inside(sid)
                )
            continue
        day = sessions.get(sid, {}).get("day")
        if day is None or not days[0] <= day <= days[-1]:
            continue  # no time for it inside the days the log covers
        from_database += 1
        by_task[task] = by_task.get(task, 0) + 1
        rows.append(
            {"class": kind, "model": model or None, "day": day, "calls": n}
            | {"usage": _usage(inp, cw, cr, out), "in_harness_total": counted}
            | inside(sid)
        )
    # A logged review with no database row (an older agent version keeps no such rows).
    for (sid, _task, model), logged in sorted(by_row.items()):
        for r in logged:
            rows.append(
                {"class": "auxiliary: background_review", "model": model or None, "day": r["ts"][:10]}
                | {"calls": r["calls"], "usage": _usage(r["input"], 0, r["cache_read"], r["output"])}
                | {"outcome": "nothing" if r["result"] == "none" else "work", "in_harness_total": False}
                | inside(sid)
            )
    chats = sorted({s["source"] for s in sessions.values() if s["source"] not in CLASS_BY_SOURCE} - {None})
    coverage = {
        "method": "hermes-runs-v1",
        "from": days[0],
        "to": days[-1],
        # when the log's earliest call was made: `merge` tells by it whether the log has rotated since
        "first_call_at": min(c["ts"] for c in calls),
        "log_begins_at": log_begins(logs),
        "calls": len(calls),
        "sessions_with_calls": len(called),
        "sources_counted_as_chats": chats,
        "calls_of_sessions_not_in_database": sum(1 for c in calls if c["sid"] in unknown),
        "reviews_logged": len(reviews),
        "reviews_logged_without_session": reviews_without_session,
        "review_rows_whose_logged_sums_differ": mismatched,
        "auxiliary_rows_in_database": len(aux),
        "auxiliary_lines_from_database": from_database,
        "auxiliary_lines_from_database_by_task": by_task,
    }
    if not_read:
        coverage["auxiliary_rows_not_read"] = not_read
    return rows, coverage


SESSION, HELPERS, SCRIPTED = "session", "sub-agent", "scripted"


def _key(name: str) -> str:
    """A session's mark in the runs file: not its id, and nothing of its text."""
    return hashlib.sha256(name.encode()).hexdigest()[:12]


def _holds_sessions(folder: Path) -> bool:
    try:
        return any(not f.name.startswith("agent-") and f.is_file() for f in folder.glob("*.jsonl"))
    except OSError:
        return False


def projects_parent(folders: list[Path], given: list[str], with_text: bool = False) -> str | None:
    """The one line for a folder given with --projects that holds no session file while its sub-folders
    do (the folder that holds the project folders), or None. The folder is named only with `with_text`."""
    for folder, name in zip(folders, given, strict=True):
        if _holds_sessions(folder):
            continue
        try:
            below = sum(1 for sub in folder.iterdir() if sub.is_dir() and _holds_sessions(sub))
        except OSError:
            continue
        if below:
            shown = name.rstrip("/") if with_text else "<folder>"
            return (
                f"this folder holds {below:,} project folder{'' if below == 1 else 's'}: name one, "
                f"or give '{shown}/*' in quotes"
            )
    return None


OTHER_AGENT = "this folder counts another agent; give this agent a folder of its own"


def database_mark(db: Path, out: Path) -> dict[str, str]:
    """Which database `<dir>/cost/` counts: a salted hash of the database's resolved path, never the
    path. A folder written before this was recorded takes the first database given. CostError when the
    folder counts another one."""
    noted: Any = None
    with contextlib.suppress(OSError, ValueError):
        noted = json.loads((out / "coverage.json").read_text(encoding="utf-8"))
    mark = noted.get("database") if isinstance(noted, dict) else None
    if isinstance(mark, dict) and isinstance(mark.get("salt"), str) and isinstance(mark.get("hash"), str):
        salt = mark["salt"]
    else:
        mark, salt = None, secrets.token_hex(16)
    path = str(db.expanduser().resolve())
    found = {"salt": salt, "hash": hashlib.sha256((salt + "\0" + path).encode()).hexdigest()}
    if mark is not None and mark["hash"] != found["hash"]:
        raise CostError(OTHER_AGENT)
    return found


def claude_code_runs(
    names: list[str], *, helper_usage: bool = False
) -> tuple[list[dict[str, Any]], dict[str, Any], set[str]]:
    """Runs from Claude Code's session files, the coverage, and the marks of everything read now."""
    from . import claude_code_import
    from .session_import import SessionImportError

    folders: list[Path] = []
    given: list[str] = []
    for name in names:
        name = os.path.expanduser(name)
        if any(mark in name for mark in "*?["):
            matched = sorted(Path(match) for match in glob.glob(name) if Path(match).is_dir())
            folders += matched
            given += [str(match) for match in matched]
        else:
            folders.append(Path(name))
            given.append(name)
    parent = projects_parent(folders, given)
    if parent:
        raise CostError(parent)
    try:
        if not folders:
            raise SessionImportError("no folder matches the patterns given with --projects")
        scan = claude_code_import.Scan(folders)
        # (mark, class, model, day) -> [calls, input, cache write, cache read, output, largest prompt]
        sums: dict[tuple[str, str, str | None, str], list[int]] = collections.defaultdict(lambda: [0] * 6)
        marks, seen_helper, counts = set(), set(), collections.Counter()

        def add(mark: str, kind: str, call: dict[str, Any], fallback: float) -> None:
            usage = [call["usage"].get(name, 0) for name in claude_code_import.USAGE]
            inp, out, cw, cr = usage
            at = call["t"] if call["t"] is not None else fallback
            day = time.strftime("%Y-%m-%d", time.localtime(at))
            line = sums[mark, kind, call.get("model"), day]
            line[0] += 1
            for n, value in enumerate((inp, cw, cr, out), start=1):
                line[n] += value
            line[5] = max(line[5], inp + cw + cr)
            counts[kind] += 1

        for session in scan.sessions:
            mark = _key(session["id"])
            marks.add(mark)
            loaded = scan.load(session["id"], label="S")
            for call in loaded["calls"]:
                add(mark, SCRIPTED if session["scripted"] else SESSION, call, session["start"])
            for call in loaded["helper_calls"]:
                if call["id"] not in seen_helper:  # a resumed session's file repeats them
                    seen_helper.add(call["id"])
                    add(mark, HELPERS, call, session["start"])
            counts["sessions_with_calls"] += bool(loaded["calls"] or loaded["helper_calls"])
        counts["helper_calls_in_session_files"] = counts[HELPERS]
        files = scan.helper_files()
        starts = {s["id"]: s["start"] for s in scan.sessions}
        for path in files:
            # below `<session id>/subagents/` the file is its session's; else it stands alone
            owner = path.parent.parent.name if path.parent.name == "subagents" else path.stem
            marks.add(_key(owner))
            if not helper_usage:
                continue
            for call in claude_code_import.usage_only(path):
                if call["id"] not in seen_helper:
                    seen_helper.add(call["id"])
                    add(_key(owner), HELPERS, call, starts.get(owner, path.stat().st_mtime))
    except SessionImportError as error:
        raise CostError(str(error)) from None
    rows = [
        {"class": kind, "model": model, "day": day, "calls": line[0], "session": mark}
        | {"usage": _usage(*line[1:5]), "largest_prompt": line[5]}
        for (mark, kind, model, day), line in sorted(
            sums.items(), key=lambda item: (item[0][3], str(item[0]))
        )
    ]
    days = sorted(row["day"] for row in rows)
    coverage = {
        "method": "claude-code-runs-v1",
        "from": days[0] if days else None,
        "to": days[-1] if days else None,
        "folders": len(folders),
        "sessions": len(scan.sessions),
        "sessions_with_calls": counts["sessions_with_calls"],
        "calls": counts[SESSION] + counts[SCRIPTED],
        "scripted_calls": counts[SCRIPTED],
        "scripted_sessions": sum(s["scripted"] for s in scan.sessions),
        "helper_calls": counts[HELPERS],
        "helper_calls_in_session_files": counts["helper_calls_in_session_files"],
        "helper_files": len(files),
        "helper_files_not_read": 0 if helper_usage else len(files),
    }
    return rows, coverage, marks


def _too_large(row: dict[str, Any]) -> bool:
    """Whether a line of a runs file holds a count too large to read (an earlier version kept them)."""
    usage = row.get("usage")
    counts = usage.values() if isinstance(usage, dict) else ()
    return too_many(row.get("calls"), row.get("largest_prompt"), *counts)


def merge_sessions(
    old: list[dict[str, Any]], new: list[dict[str, Any]], marks: set[str], coverage: dict[str, Any]
) -> list[dict[str, Any]]:
    """Lines of sessions whose files are gone are kept; every session read now is written afresh."""
    kept = [row for row in old if isinstance(row.get("session"), str) and row["session"] not in marks]
    kept = [row for row in kept if isinstance(row.get("day"), str)]
    if kept:
        coverage["kept_from_earlier_runs"] = len(kept)
        coverage["from"] = min([row["day"] for row in kept] + [coverage["from"] or "9999"])
        coverage["to"] = max([row["day"] for row in kept] + [coverage["to"] or ""])
    return sorted(kept + new, key=lambda row: row["day"])


#: The day a line of the record that does not read was of, when its text still shows it.
SHOWN_DAY = re.compile(r'"day"\s*:\s*"(\d{4}-\d\d-\d\d)"')


def _is_day(value: Any) -> bool:
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d\d-\d\d", value):
        return False
    try:
        date.fromisoformat(value)
    except ValueError:
        return False
    return True


def _reads(row: Any) -> bool:
    """Whether a line of the record says what every line says: its day, its class (and a scheduled one its
    job) and its token counts, by their names and as numbers."""
    if not isinstance(row, dict) or not _is_day(row.get("day")) or _too_large(row):
        return False
    kind, usage = row.get("class"), row.get("usage")
    if not isinstance(kind, str) or not kind.strip() or not isinstance(usage, dict) or not usage:
        return False
    if kind == "scheduled" and not isinstance(row.get("job"), str):
        return False
    return all(name in _usage(0, 0, 0, 0) and (n is None or number(n)) for name, n in usage.items())


def read_record(path: Path) -> tuple[list[dict[str, Any]], list[str | None]]:
    """The cost record's lines, and for each line that does not read (`_reads`) its day, None when its text
    shows none: counted as it stands, the day it was of would look cheaper than it was. `coverage.json`
    beside it holds how many lines were written: each one gone since is a line that shows no day."""
    rows: list[dict[str, Any]] = []
    damaged: list[str | None] = []
    for line in file_lines(path, errors="replace"):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except (ValueError, RecursionError):
            row = None
        if _reads(row):
            rows.append(row)
            continue
        shown = SHOWN_DAY.search(line)
        damaged.append(shown[1] if shown and _is_day(shown[1]) else None)
    written = None
    with contextlib.suppress(OSError, ValueError, AttributeError):
        written = json.loads(path.with_name("coverage.json").read_text(encoding="utf-8")).get("lines")
    if isinstance(written, int) and not isinstance(written, bool):
        damaged += [None] * min(max(written - len(rows) - len(damaged), 0), written)
    return rows, damaged


def session_marks(db_path: Path) -> set[str] | None:
    """The mark of every session the database holds now; None when it cannot be read."""
    try:
        db = sqlite3.connect(f"{Path(db_path).resolve().as_uri()}?mode=ro", uri=True)
        try:
            return {_key(row[0]) for row in db.execute("SELECT id FROM sessions") if isinstance(row[0], str)}
        finally:
            db.close()
    except (OSError, sqlite3.Error):
        return None


REVIEW = "auxiliary: background_review"
#: Classes whose run is one line on the day of its first call, also when it ran past midnight.
WHOLE_RUNS = ("scheduled", "oneshot")


def _run_of(row: dict[str, Any]) -> tuple[str, str, str]:
    """What two readings of one run have in common: its session, class and model (a review's model comes
    from a line of the log of its own, which one of the readings may not hold)."""
    kind = str(row.get("class"))
    return str(row.get("session")), kind, "" if kind == REVIEW else str(row.get("model"))


def _calls(rows: list[dict[str, Any]]) -> int:
    return sum(n for row in rows if isinstance(n := row.get("calls", 1), int))


def _by_run(rows: list[dict[str, Any]]) -> dict[tuple[str, str, str], list[dict[str, Any]]]:
    found: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
    for row in rows:
        found.setdefault(_run_of(row), []).append(row)
    return found


def _fuller(old: list[dict[str, Any]], new: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Two readings of the same day, neither whole: for each run the lines with more calls (the earlier
    reading's on a tie). A line of no call says nothing of a session the other reading holds calls of."""
    was, now = _by_run(old), _by_run(new)
    busy = {key[:2] for side in (was, now) for key, rows in side.items() if _calls(rows)}
    kept = []
    for key in [*was, *(key for key in now if key not in was)]:
        rows = max(was.get(key, []), now.get(key, []), key=_calls)
        if _calls(rows) or key[:2] not in busy:
            kept += rows
    return kept


def _fold(
    kept: list[dict[str, Any]], new: list[dict[str, Any]]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """A scheduled or one-shot run that began before the log's first day and went on into it: what the log
    still holds of it is not a run of that day. One line stays, on the day the run began, with the calls
    of the fuller reading."""
    held = {_run_of(row): n for n, row in enumerate(kept) if row.get("class") in WHOLE_RUNS}
    begun = {key[:2]: kept[n]["day"] for key, n in held.items()}
    kept, rest = list(kept), []
    for row in new:
        key = _run_of(row)
        if row.get("class") not in WHOLE_RUNS or not isinstance(row.get("session"), str):
            rest.append(row)
        elif key in held:
            if _calls([row]) > _calls([kept[held[key]]]):
                kept[held[key]] = row | {"day": begun[key[:2]]}
        elif key[:2] in begun:
            if _calls([row]):  # the same run on another model
                kept.append(row | {"day": begun[key[:2]]})
        else:
            rest.append(row)
    return kept, rest


def merge(
    old: list[dict[str, Any]],
    new: list[dict[str, Any]],
    coverage: dict[str, Any],
    old_coverage: dict[str, Any] | None = None,
    damaged: list[str | None] | None = None,
    present: set[str] | None = None,
) -> list[dict[str, Any]]:
    """Lines of days before what the log now covers are kept; every later day is written afresh.

    **The log's first day.** When the log's earliest call is later than the earliest the record ever read
    (`first_call_at`), the log has rotated, and its first day may be cut. The fuller line of each run is
    kept, never both. A record brought up to date after that day had ended holds it whole; else the day is
    a gap, unless the record held nothing of it and the log goes back to before the last reading. A run
    that began the day before stays one line, on that day (`_fold`).

    **A session that is no longer in the database** (`present`: the marks of those that are; a person can
    delete one) keeps its lines: its calls were made, and are now in the log only.

    **Gaps** (build 54, review H2): `coverage["gaps"]` holds as [from, to] the days of which calls may be
    missing. When the record ends before the log's first day, they are the days between, with the log's
    first day (it holds only the end of it) and, when the record was last read on its own last day and the
    log does not go back to then, that day too. So is the day of a line of the record that does not read
    (`damaged`: its day, or None for a line that shows none, which makes every day kept a gap), unless the
    log still holds the day whole. So is every day kept by a version before `first_call_at` was noted: it
    wrote the log's first day afresh each time, also when the log had been cut. A gap noted before is kept
    until a log holds its days again. Readers count no gap day as a day."""
    start = coverage["from"]
    earlier = old_coverage if isinstance(old_coverage, dict) else {}
    last, was_first, first = earlier.get("to"), earlier.get("first_call_at"), coverage.get("first_call_at")
    old = [row for row in old if isinstance(row.get("day"), str)]
    kept = [row for row in old if row["day"] < start]
    same = [row for row in old if row["day"] == start]
    gaps: list[list[str]] = []
    if not isinstance(was_first, str) and old:
        # a record written before this was noted: its first day from midnight, so what it holds is kept
        was_first = min(row["day"] for row in old) + " 00:00:00,000"
        if isinstance(first, str) and earlier.get("kept_from_earlier_runs"):
            gaps.append([was_first[:10], start])
    rotated = isinstance(first, str) and isinstance(was_first, str) and first > was_first
    if rotated:
        coverage["first_call_at"] = was_first
    made = earlier.get("made") if isinstance(earlier.get("made"), str) else None
    begins = coverage.get("log_begins_at")
    #: the log goes back to before the record was last brought up to date: no call since then is lost
    unbroken = made is not None and isinstance(begins, str) and begins[:16] < made

    def ended(day: str) -> bool:
        """Whether the record was last brought up to date after this day had ended."""
        return (isinstance(last, str) and last > day) or (made is not None and made[:10] > day)

    gaps += [
        [lo, min(hi, start)]
        for lo, hi in (g for g in earlier.get("gaps") or [] if isinstance(g, list) and len(g) == 2)
        if isinstance(lo, str) and isinstance(hi, str) and (lo < start or (rotated and lo == start))
    ]
    if present is not None:
        gone = [r for r in old if isinstance(r.get("session"), str) and r["session"] not in present]
        new = new + [r for r in gone if r["day"] > start or (r["day"] == start and not rotated)]
    if kept:
        new = [row for row in new if row["day"] >= start]
        kept, new = _fold(kept, new)
        coverage["from"] = min(row["day"] for row in kept)
        coverage["kept_from_earlier_runs"] = len(kept)
    if rotated:
        if same:
            first_day = [row for row in new if row["day"] == start]
            new = _fuller(same, first_day) + [row for row in new if row["day"] != start]
        if not ended(start) and (same or not unbroken):
            gaps.append([start, start])
    if kept and isinstance(last, str) and isinstance(start, str):
        try:
            after_last = (date.fromisoformat(last) + timedelta(days=1)).isoformat()
        except ValueError:
            after_last = None
        if after_last is not None and last < start and made is not None and not ended(last) and not unbroken:
            gaps.append([last, start])  # read in the middle of its last day; the log lost the rest
        elif after_last is not None and after_last < start:
            gaps.append([after_last, start])
    for day in damaged or []:
        noted = earlier.get("from")
        lo = day or (noted if _is_day(noted) else coverage["from"])
        if rotated and lo <= start:
            gaps.append([lo, day or start])
            coverage["from"] = min(coverage["from"], lo)
    if gaps:
        coverage["gaps"] = [gap for n, gap in enumerate(gaps) if gap not in gaps[:n]]
    return kept + new


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="satis_counter.cost", description=__doc__.split("\n\n")[0])
    p.add_argument("--dir", required=True, help="the counter's private folder; `cost/` is written inside it")
    p.add_argument("--state-db", default="~/.hermes/state.db", help="the agent's database, read only")
    p.add_argument(
        "--log", nargs="+", help="the agent's log files (default: logs/agent.log* beside the database)"
    )
    p.add_argument(
        "--reader", choices=("hermes", "claude-code"), default="hermes",
        help="whose record to read (default: hermes, its database and log)",
    )  # fmt: skip
    p.add_argument(
        "--projects", nargs="+", metavar="FOLDER",
        help="with --reader claude-code: each project folder of session files, by name or by a pattern",
    )  # fmt: skip
    p.add_argument(
        "--helper-usage", action="store_true",
        help="with --reader claude-code: also take the token counts (only) from helper agents' own files",
    )  # fmt: skip
    # the receipt's own help texts: the cost section printed below the count line is the receipt's
    p.add_argument("--until", help="the day after the last day counted, YYYY-MM-DD (default: today)")
    p.add_argument("--days", type=int, default=7, help="days in the period (default 7)")
    p.add_argument("--prices", help="a price file, for money in the agent's cost lines (else tokens)")
    p.add_argument("--with-text", action="store_true", help="add the names of scheduled jobs")
    return p


def section(
    folder: Path, *, until: date, days: int, prices: Path | None, agent: str, with_text: bool
) -> list[str]:
    """The receipt's cost section for the `days` whole days before `until`, by the receipt's own code,
    then one line a day; one line when the record has no day in the period."""
    from . import receipt

    cost = receipt._cost(folder, prices, until, days, with_text=with_text)
    if cost is None:
        return []
    first = until - timedelta(days=days)
    runs = receipt.cost_ledger.read_runs(folder / "cost" / "runs.jsonl")
    if not any(run["day"] and first.isoformat() <= run["day"] < until.isoformat() for run in runs):
        if not cost["covers_from"]:
            return [f"No model call in the last {days} days in the record."]
        after = (date.fromisoformat(cost["covers_to"]) + timedelta(days=1)).isoformat()
        return [
            f"No model call in the last {days} days in the record "
            f"(it covers {cost['covers_from']} to {cost['covers_to']}); "
            f"give --until {after} to see its last {days} days."
        ]
    sheets: dict[str, Any] = {}
    if prices is not None:
        sheets, _lifetime = receipt.session_cost.read_prices(Path(prices).expanduser())
    found = {
        "cost": cost,
        "days": days,
        "from": first.isoformat(),
        "to": (until - timedelta(days=1)).isoformat(),
        "agent": agent,
        # it has just read the log (or the session files) to its end: a later day is not in it
        "record_just_read": True,
    }
    lines = receipt._cost_lines(found, with_text=with_text)
    lines.append("  by day (money; calls):" if cost["priced"] else "  by day (tokens; calls):")
    for n in range(days):
        day = first + timedelta(days=n)
        if not cost["covers_from"] or not cost["covers_from"] <= day.isoformat() <= cost["covers_to"]:
            lines.append(f"    {day.isoformat()}: not in the cost record")
            continue
        # the same rows the section's total sums: the runs whose day is this day
        total = receipt._cost_period(runs, sheets, day, day + timedelta(days=1))["total"]
        lines.append(
            f"    {day.isoformat()}: {receipt._amount(total, cost['priced'])}; "
            f"{total['calls']:,} call{'' if total['calls'] == 1 else 's'}"
        )
    # the names a price file has to give: the owner's setup, so only with --with-text
    if with_text:
        earlier = (first - timedelta(days=days)).isoformat()
        models = sorted(
            {
                run.get("model") or "(not recorded)"
                for run in runs
                if run["day"] and earlier <= run["day"] < until.isoformat() and run.get("calls", 1) > 0
            }
        )
        lines.append(
            f"  models counted in these days and the days before: {', '.join(models)} "
            "(a --prices file names them)"
        )
    else:
        lines.append("  model names: shown with --with-text (a --prices file names them)")
    return lines


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        until = date.fromisoformat(args.until) if args.until else date.fromtimestamp(time.time())
    except ValueError as error:
        print(f"satis_counter.cost: --until: {error}", file=sys.stderr)
        return 2
    if args.days < 1:
        print("satis_counter.cost: --days is 1 or more", file=sys.stderr)
        return 2
    db = Path(args.state_db).expanduser()
    logs = (
        [Path(p).expanduser() for p in args.log]
        if args.log
        else sorted((db.parent / "logs").glob("agent.log*"))
    )
    out = Path(args.dir).expanduser() / "cost"
    if (args.reader == "claude-code") != bool(args.projects) or (args.helper_usage and not args.projects):
        print(
            "satis_counter.cost: --reader claude-code needs --projects FOLDER [FOLDER ...] (no folder is "
            "read by default); --projects and --helper-usage are for that reader only",
            file=sys.stderr,
        )
        return 2
    marks: set[str] | None = None
    made = time.strftime("%Y-%m-%d %H:%M")  # before the log is read: a call after it is of the next reading
    try:
        if args.projects:
            rows, coverage, marks = claude_code_runs(args.projects, helper_usage=args.helper_usage)
        else:
            database = database_mark(db, out)
            rows, coverage = make_runs(db, logs, from_home=not args.log)
            coverage["database"] = database
    except CostError as error:
        print(f"satis_counter.cost: {error}", file=sys.stderr)
        return 2
    own_folder(out.parent)
    os.makedirs(out, mode=0o700, exist_ok=True)
    old, damaged = read_record(out / "runs.jsonl") if (out / "runs.jsonl").is_file() else ([], [])
    old_coverage = None
    if marks is None:
        with contextlib.suppress(OSError, ValueError):
            old_coverage = json.loads((out / "coverage.json").read_text(encoding="utf-8"))
    rows = (
        merge(old, rows, coverage, old_coverage, damaged, session_marks(db))
        if marks is None
        else merge_sessions(old, rows, marks, coverage)
    )
    coverage["lines"] = len(rows)
    coverage["made"] = made
    for name, text in (
        ("runs.jsonl", "".join(json.dumps(row, sort_keys=True) + "\n" for row in rows)),
        ("coverage.json", json.dumps(coverage, indent=2, sort_keys=True) + "\n"),
    ):
        replace_file(out / (name + ".tmp"), out / name, text)
    if damaged:
        one = len(damaged) == 1
        print(
            f"{len(damaged):,} line{'' if one else 's'} of the cost record did not read, or "
            f"{'is' if one else 'are'} gone, and {'is' if one else 'are'} left out"
            + (
                ": the days written afresh from the log are whole again; any other day "
                f"{'it' if one else 'they'} may be of is counted by `saved` in no window."
                if marks is None
                else "; the sessions whose files are still there are written afresh."
            )
        )
    if marks is not None:
        left = coverage["helper_files_not_read"]
        print(
            f"{_lines_in_record(rows, coverage)}: "
            f"{coverage['calls']:,} model call{'' if coverage['calls'] == 1 else 's'} in "
            f"{coverage['sessions_with_calls']:,} "
            f"session{'' if coverage['sessions_with_calls'] == 1 else 's'}, "
            f"{coverage['helper_calls']:,} calls of "
            "helper agents."
            + (
                f" Not read: {left:,} helper agent file{'' if left == 1 else 's'} beside the sessions; "
                "their calls are not in the cost (--helper-usage takes their token counts only)."
                + (
                    " That is more helper files than sessions: what is left out may be a large part "
                    "of the spend."
                    if left > coverage["sessions"]
                    else ""
                )
                if left
                else ""
            )
            + (
                f" {coverage['scripted_calls']:,} of the calls are in {coverage['scripted_sessions']:,} "
                f"session{'' if coverage['scripted_sessions'] == 1 else 's'} a script started "
                '(class "scripted").'
                if coverage["scripted_sessions"]
                else ""
            )
        )
        return _print_section(args, out.parent, until, "claude-code")
    sessions, reviews = coverage["sessions_with_calls"], coverage["reviews_logged"]
    print(
        f"{_lines_in_record(rows, coverage)}: "
        f"{coverage['calls']:,} model call{'' if coverage['calls'] == 1 else 's'} "
        f"in {sessions:,} session{'' if sessions == 1 else 's'}, {reviews:,} background "
        f"review{'' if reviews == 1 else 's'} in the log" + _side_rows(coverage) + "."
    )
    others = other_profiles(db)
    if others:
        names = f" ({', '.join(others)})" if args.with_text else ""
        print(
            f"This home has {len(others)} other profile{'' if len(others) == 1 else 's'}{names}, not counted "
            "here; count one with its own --dir and --state-db profiles/NAME/state.db."
        )
    return _print_section(args, out.parent, until, "hermes")


def _lines_in_record(rows: list[dict[str, Any]], coverage: dict[str, Any]) -> str:
    """The count line's start: whose lines these are (the cost record's, not the log's), and their days."""
    days = f"{coverage['from']} to {coverage['to']}"
    if len(rows) == 1:
        return f"1 line in the cost record for {days}"
    return f"{len(rows):,} lines in the cost record for {days}"


def _side_rows(coverage: dict[str, Any]) -> str:
    """The count line's part on the side-call rows taken from the database, by kind in fixed words."""
    side = coverage.get("auxiliary_lines_from_database", 0)
    if not side:
        return ""
    kinds: dict[str, int] = {}
    for task, n in (coverage.get("auxiliary_lines_from_database_by_task") or {}).items():
        word = AUX_WORDS.get(task, "other")
        kinds[word] = kinds.get(word, 0) + n
    if len(kinds) == 1:
        ((word, n),) = kinds.items()
        return f"; {n:,} {word} row{'' if n == 1 else 's'} from the database"
    order = [*AUX_WORDS.values(), "other"]
    parts = ", ".join(f"{kinds[word]:,} {word}" for word in order if word in kinds)
    return f"; {side:,} side-call row{'' if side == 1 else 's'} from the database" + (
        f" ({parts})" if parts else ""
    )


def other_profiles(db: Path) -> list[str]:
    """The home's profiles other than the one whose database is given: the home's own database ("the
    home's own") and each `profiles/NAME/state.db`, as the token page lists them. The home is the
    database's folder, or the folder above `profiles` for a profile's database. Names only, for
    `--with-text`; the count is all the plain page says."""
    try:
        given = db.expanduser().resolve()
    except (OSError, RuntimeError):
        given = db.expanduser()
    home = given.parent
    if home.parent.name == "profiles":
        home = home.parent.parent
    found = [("the home's own", home / "state.db")]
    with contextlib.suppress(OSError):
        found += sorted(
            (p.name, p / "state.db")
            for p in (home / "profiles").iterdir()
            if p.is_dir() and not p.name.startswith(".")
        )
    others = []
    for name, path in found:
        try:
            if path.is_file() and path.resolve() != given:
                others.append(name)
        except (OSError, RuntimeError):
            continue
    return others


def _print_section(args: argparse.Namespace, folder: Path, until: date, agent: str) -> int:
    """A blank line, then the receipt's cost section and the day lines (nothing when there is none)."""
    from . import receipt

    ledger, prices = receipt.cost_ledger, receipt.session_cost
    failed = (receipt.ReceiptError, ledger.CostLedgerError, prices.SessionCostError)
    try:
        lines = section(
            folder,
            until=until,
            days=args.days,
            prices=Path(args.prices) if args.prices else None,
            agent=agent,
            with_text=args.with_text,
        )
    except failed as error:
        print(f"satis_counter.cost: {str(error).replace(str(folder), folder.name)}", file=sys.stderr)
        return 2
    if lines:
        print()
        print("\n".join(lines))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
