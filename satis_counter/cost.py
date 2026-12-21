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
these files; give it `--prices FILE` for money, else it shows tokens.

How a run is classed, from the session's `source`: `cron` is "scheduled", `kanban` and
`subagent` are "sub-agent", `oneshot` is "oneshot", every other source is "interactive"
(a person's chats on any channel; `coverage.json` lists the sources counted so). The agent's own
side calls (background reviews, cache refreshes, titles, summaries) are "auxiliary: <task>".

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
no longer covers).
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
import glob
import hashlib
import json
import os
import re
import secrets
import sqlite3
import time
from datetime import datetime
from pathlib import Path
from typing import Any

CLASS_BY_SOURCE = {
    "cron": "scheduled",
    "kanban": "sub-agent",
    "subagent": "sub-agent",
    "oneshot": "oneshot",
}
CHATS = "interactive"
SILENT = {"[SILENT]", "SILENT", "NO_REPLY", "NO REPLY"}
#: The harness's session total holds the task-less rows and these tasks' rows.
IN_TOTAL = ("cache_warm",)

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
                    key = (line[:23], sid, n, inp, out)
                    if key in seen:  # rotated logs can overlap
                        continue
                    seen.add(key)
                    calls.append(
                        {"day": day, "sid": sid, "model": model, "prompt": int(inp)}
                        | {"out": int(out), "cr": int(cr or 0), "w": int(w or 0)}
                        | {"ts": line[:23], "n": int(n)}
                    )
                elif REVIEW_PROMPT in line:
                    m = REVIEW_TURN.match(line)
                    if m:
                        turns.append({"ts": m[1], "sid": m[2], "model": m[3]})
                elif "Background review complete" in line:
                    m = REVIEW_DONE.match(line)
                    if m and (m[1], m[2]) not in seen:
                        seen.add((m[1], m[2]))
                        done.append(
                            {"ts": m[1], "sid": m[2], "calls": int(m[3]), "input": int(m[4])}
                            | {"output": int(m[5]), "cache_read": int(m[6]), "result": m[7]}
                        )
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


def silent(text: str | None) -> bool:
    if text is None:
        return True
    lines = [line.strip().upper() for line in text.strip().splitlines() if line.strip()]
    return text.strip().upper() in SILENT or bool(lines and (lines[0] in SILENT or lines[-1] in SILENT))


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
    if isinstance(started, (int, float)) and not isinstance(started, bool):
        try:
            return datetime.fromtimestamp(started).date().isoformat()
        except (OverflowError, OSError, ValueError):
            return None
    if isinstance(started, str) and re.match(r"\d{4}-\d\d-\d\d", started):
        return started[:10]
    return None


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
    db = sqlite3.connect(f"{Path(db_path).resolve().as_uri()}?mode=ro", uri=True)
    try:
        have = _columns(db, "sessions")
        if not {"id", "source"} <= have:
            raise CostError("the database has no `sessions` table with `id` and `source`")
        wanted = [c if c in have else f"NULL AS {c}" for c in ("title", "model", "started_at")]
        sessions = {
            r[0]: {"source": r[1], "title": r[2], "model": r[3], "day": _day(r[4])}
            for r in db.execute(f"SELECT id, source, {', '.join(wanted)} FROM sessions")  # noqa: S608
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
            row["job"] = (sessions[sid]["title"] or "").split(" · ")[0].strip() or "(no name)"
            if sid in last_reply:
                row["outcome"] = "nothing" if silent(last_reply[sid]) else "work"
        rows.append(row)
    called = {sid for sid, _model, _day in by_key}
    for sid, s in sessions.items():
        # A session that called no model, inside the days the log covers: a run, at no cost.
        if sid not in called and s["day"] and days[0] <= s["day"] <= days[-1]:
            row = {"class": kind_of(sid), "model": s["model"], "day": s["day"], "calls": 0}
            row |= {"usage": _usage(0, 0, 0, 0), "in_harness_total": True, "session": _key(sid)}
            if row["class"] == "scheduled":
                row["job"] = (s["title"] or "").split(" · ")[0].strip() or "(no name)"
            rows.append(row)

    # Auxiliary calls. Background reviews one line per logged review; the rest one per database row.
    aux: dict[tuple[str, str, str], list[int]] = collections.defaultdict(lambda: [0] * 5)
    for sid, task, model, n, inp, out, cr, cw in aux_rows:
        a = aux[(sid, task, model or "")]
        for i, value in enumerate((n, inp, out, cr, cw)):
            a[i] += value or 0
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
        "calls": len(calls),
        "sessions_with_calls": len(called),
        "sources_counted_as_chats": chats,
        "calls_of_sessions_not_in_database": sum(1 for c in calls if c["sid"] in unknown),
        "reviews_logged": len(reviews),
        "reviews_logged_without_session": reviews_without_session,
        "review_rows_whose_logged_sums_differ": mismatched,
        "auxiliary_rows_in_database": len(aux),
        "auxiliary_lines_from_database": from_database,
    }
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


def merge(
    old: list[dict[str, Any]], new: list[dict[str, Any]], coverage: dict[str, Any]
) -> list[dict[str, Any]]:
    """Lines of days before what the log now covers are kept; every later day is written afresh."""
    kept = [row for row in old if isinstance(row.get("day"), str) and row["day"] < coverage["from"]]
    if kept:
        coverage["from"] = min(row["day"] for row in kept)
        coverage["kept_from_earlier_runs"] = len(kept)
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
    return p


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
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
    old = []
    if (out / "runs.jsonl").is_file():
        for line in (out / "runs.jsonl").read_text(encoding="utf-8").splitlines():
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict):
                old.append(row)
    rows = merge(old, rows, coverage) if marks is None else merge_sessions(old, rows, marks, coverage)
    coverage["made"] = time.strftime("%Y-%m-%d %H:%M")
    for name, text in (
        ("runs.jsonl", "".join(json.dumps(row, sort_keys=True) + "\n" for row in rows)),
        ("coverage.json", json.dumps(coverage, indent=2, sort_keys=True) + "\n"),
    ):
        tmp = out / (name + ".tmp")
        tmp.write_text(text, encoding="utf-8")
        os.chmod(tmp, 0o600)
        os.replace(tmp, out / name)
    if marks is not None:
        left = coverage["helper_files_not_read"]
        print(
            f"{len(rows):,} line{'' if len(rows) == 1 else 's'} for {coverage['from']} to {coverage['to']}: "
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
        return 0
    sessions, reviews = coverage["sessions_with_calls"], coverage["reviews_logged"]
    side = coverage.get("auxiliary_lines_from_database", 0)
    print(
        f"{len(rows):,} line{'' if len(rows) == 1 else 's'} for {coverage['from']} to {coverage['to']}: "
        f"{coverage['calls']:,} model call{'' if coverage['calls'] == 1 else 's'} "
        f"in {sessions:,} session{'' if sessions == 1 else 's'}, {reviews:,} background "
        f"review{'' if reviews == 1 else 's'} in the log"
        + (f"; {side:,} side-call row{'' if side == 1 else 's'} from the database" if side else "")
        + "."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
