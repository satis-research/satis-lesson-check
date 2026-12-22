"""Reading for `satis_counter.where`: one Hermes profile's own record, read-only, as plain numbers.

Every reader here returns counts and ids (the names of the tools a silent run called are read in
`where_quiet`). Text is read in two places only, and never kept: a
scheduled run's last reply (when the harness keeps no per-fire file), tested in memory for the
"nothing to report" mark; and a job's prompt in `cron/jobs.json`, compared with its name so that a
name the harness made from the prompt is not taken for a name, and scanned for dates (`where_dates`),
of which only the latest is kept.

Facts of the harness this relies on (read in its source, version 0.23.6):

- Tokens. Every main-loop call is queued as a delta (`agent/turn_usage.py:337-354`) and written by
  `update_token_counts` into `sessions` and into `session_model_usage` with `task = ''`, or with
  the turn's route task (`voice_chat`, `agent/voice_turn_route.py:26`). Only an `absolute=True`
  update skips `session_model_usage` (`persistence/sqlite/conversation/_store/usage.py:158`). The
  queued path never sets it (`persistence/sqlite/conversation/usage.py:31-54`), but a managed
  worker's receipt may (`persistence/sqlite/workers/_receipt.py:81,89`). So a session with no
  conversation row, or with one whose token columns are all empty, is read from its `sessions` totals
  instead.
- Background calls (`record_auxiliary_usage`, same file, line 238) are rows with their own task and
  are not in the `sessions` totals: each is counted once, as its row.
- `input_tokens` excludes cache reads and cache writes: the harness's prompt is
  input + cache read + cache write, and its total is prompt + output (`agent/usage_pricing.py:81-86`).
  `reasoning_tokens` is not added: it is not in the harness's own total either.
- A scheduled run's job: `session_admissions.request_id = 'cron:<job>:<execution>'` for the
  principal `cron-owner`; older runs have the session id `cron_<job>_<YYYYMMDD_HHMMSS>`
  (`cron/scheduler.py`, `run_job`). A compressed run goes on in child sessions with the same source.
- Refusals: one log line per failed call attempt (`agent/turn_api_error.py:164`, written at
  `agent/turn_recovery.py:1366-1369`): `API call failed (attempt n/m) error_type=<class> thread=...
  provider=<plan> base_url=... model=... summary=HTTP 429: ...`. The log line is
  `<time> <LEVEL> [<session id>] <logger>: <message>`, or `<time> - <logger> - <LEVEL> [<session id>] -
  <message>` in the verbose form; the time is local, `YYYY-MM-DD HH:MM:SS,mmm`, and the bracket is
  absent when the thread has no session (`hermes_logging.py:107-108,276-277`). So one refused call
  is several lines: `n` counts the retries of that call (`retry_count += 1` before each line,
  `agent/turn_api_error.py:158`; set back to 0 for a new call or a fallback, same file, 347, 393,
  419). The lines are grouped by their session tag: the gateway runs many sessions on one thread
  name and their retries interleave. Only a line with no tag is grouped by `thread=<name>:<ident>`,
  the thread making it (`agent/client_lifecycle.py:159-164`). A call is counted once: an attempt
  line starts a new call when its `n` is 1 or not above the last `n` seen in the same group and
  plan (a log that starts mid-call still counts that call once). On a real home each refused call
  was three lines. A call keeps the tag of its line, inside this command only: `whose` looks it up among
  the sessions of the database, to tell the run of a job from other work. It is never printed.
- The per-fire file `cron/usage_audit.jsonl` (`cron/scheduler.py`, `_FireAudit`): one line a fire
  that reached the agent, time in UTC, with the model the fire ran on (`model`, line 2428). Two keys
  have a second name, from one person's words about their own file (no such file was seen): the time is
  read from `timestamp` when `ts` is absent, the model from `model_used` when `model` is absent. A line
  without `response_silent` does not say whether the run was silent: unless it holds an error, its
  outcome is "no reply stored", never "said nothing" and never "said something".
- `cron/jobs.json`: a job without a name is named from the first 50 characters of its prompt
  (`cron/jobs.py:1858-1864`); the prompt is the key `prompt`. A job is paused by its exact id
  (`hermes cron pause <job id>`: `hermes_cli/subcommands/cron.py:204-205`, `hermes_cli/cron.py:1030`,
  `cron/jobs.py:1936-1951`), in another profile with `-p <profile>` before the command
  (`hermes_cli/_parser.py:17,462-466`; a profile id matches `hermes_constants.py:415`).
- Task board: one board for the whole home, `<home>/kanban.db`, shared by every profile; named
  boards live in `<home>/kanban/boards/<slug>/` and are counted, not read (`hermes_cli/kanban_db.py:1-9,
  400-418,564-567`). Table `task_runs` (`kanban_db.py:911-935`): `id, task_id, profile, step_key,
  status, ..., started_at, ended_at, outcome, summary, metadata, error`; times are whole seconds; a
  closed run's `status` is its `outcome` (`kanban_db.py:1817-1844`), and a worker stopped by a rate
  limit is booked `rate_limited` (`kanban_db_dispatch.py:1018-1027,1085-1093`), so every status
  column present is read. The run's profile names the agent it was for. Only the task id, the
  profile, the times and the status are selected: never a title, a summary or an error. A task is
  blocked with `hermes kanban block <task id>` (`kanban_parser.py:315-318`), which needs no profile.
- Opening read-only: `?mode=ro` on a WAL database whose `-wal` file is absent creates `-shm` and
  `-wal`, so such a file is opened with `?mode=ro&immutable=1`, which creates nothing (`open_ro`).
"""

from __future__ import annotations

import collections
import json
import math
import os
import re
import sqlite3
from collections.abc import Mapping
from datetime import date, datetime
from pathlib import Path
from typing import Any

from . import cost, where_dates
from .weights import cache_read_weight, weighted

USAGE = ("input", "cache_write", "cache_read", "output")
#: Session sources (`sessions.source`). `cron`: a scheduled run (`cron/scheduler.py`, platform="cron").
#: `kanban`: a task-board worker (`hermes_cli/kanban_db_dispatch.py:2580`). `"subagent"`: a helper the
#: agent started (`agent/subagents/child_run.py:61`). Every other source (cli, tui, gui, a chat
#: platform, `oneshot` for `chat -q`, `tool` for an outside program, `local`, `unknown`) is a person
#: or their own program asking: "you typing".
YOU, AGENTS, SCHEDULED, BACKGROUND = "you typing", "agents for agents", "scheduled", "background"
COLUMNS = (YOU, AGENTS, SCHEDULED, BACKGROUND)
BY_SOURCE = {"cron": SCHEDULED, "kanban": AGENTS, "subagent": AGENTS}
#: A row with one of these tasks is the conversation itself on another route: it is in the
#: session's own totals (`update_token_counts`, task argument), so it counts in its session's source.
CONVERSATION_TASKS = cost.CONVERSATION_TASKS
REVIEW_TASK = "background_review"
CHECK_TASK = "satis_lesson_check"
CRON_OWNER = "cron-owner"
LEGACY_RUN = re.compile(r"cron_(.+)_\d{8}_\d{6}")
#: One failed call attempt: time, attempt number, error class, plan. A refusal is a rate limit or a
#: usage limit (HTTP 429).
ATTEMPT = re.compile(
    r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d),\d+ .*?API call failed \(attempt (\d+)[^)]*\) "
    r"error_type=(\S+) .*?\bprovider=(.+?(?= base_url=)|\S+)"
)
THREAD = re.compile(r"\bthread=(\S+)")
#: The session tag of a log line: the bracket right after the level, in both log forms.
SESSION = re.compile(r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d,\d+ (?:- \S+ - )?[A-Z]+ \[([^\]]+)\] ")
#: A model name as the per-fire file records it, printed only in this shape (never a path).
MODEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:@+/-]{0,47}")
#: A plan, a session source or a task is printed as recorded only in that shape and without these: a model's
#: name may hold them, in the others they are a path or an address (`plain`).
NOT_IN_A_LABEL = frozenset("/\\@")
#: The most characters of any other recorded label with --with-text: the token table's first column.
LABEL_WIDTH = 22
NO_PLAN, NO_SOURCE = "plan not recorded", "not recorded"
STARTS = Path("plugin-data") / "satis_lesson_check" / "starts.jsonl"
#: Whose a refused call was (`whose`).
OF_JOB, OF_CHAT, OF_ELSE, NO_TAG, NOT_KNOWN = "job", "chat", "else", "no tag", "not known"
#: Sources that are neither a chat nor a scheduled run: something outside the agent's own schedule can
#: start them again and again.
NO_CHAT = ("kanban", "oneshot", "tool", "local", "unknown")
DB_ERRORS = (sqlite3.Error, OSError, ValueError, TypeError, OverflowError)
#: The task board (see the module's note). Of each tuple of columns the first present is read.
BOARD = "kanban.db"
REFUSED_RUN = "rate_limited"
BOARD_PROFILE = ("profile", "assignee", "worker_profile")
BOARD_TASK = ("task_id", "task")
BOARD_STARTED = ("started_at", "start_time", "started", "created_at")
BOARD_ENDED = ("ended_at", "finished_at", "completed_at")
#: Every one of these present is read: a run is refused when any of them says so.
BOARD_STATUS = ("status", "outcome", "state")
#: A job's script whose file name starts with this is a wrapper of `satis_counter.shadow`: it runs a
#: pre-check in shadow and wakes the model at every tick, so it is no pre-check that skips anything.
SHADOW_PREFIX = "satis_shadow_"


def day_start(day: date) -> float:
    """The local midnight that starts `day`, in seconds."""
    return datetime(day.year, day.month, day.day).timestamp()


def local_day(t: float) -> date:
    return datetime.fromtimestamp(t).date()


def _num(value: Any) -> int:
    if not isinstance(value, int) or isinstance(value, bool):
        return 0
    return value if 0 < value <= cost.MOST_TOKENS else 0


#: A time of the record in seconds; None when it is no number or of no year from 2000 to 2100.
_time = cost.read_time


def iso_time(text: str) -> float:
    """A time written as ISO text, in seconds; ValueError when it is outside the years a time can be of."""
    t = _time(datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp())
    if t is None:
        raise ValueError("no time of these years")
    return t


def _columns(db: sqlite3.Connection, table: str) -> set[str]:
    return {row[1] for row in db.execute(f"PRAGMA table_info({table})")}


def _pick(have: set[str], wanted: tuple[str, ...]) -> str:
    return ", ".join(c if c in have else f"NULL AS {c}" for c in wanted)


def open_ro(path: Path) -> sqlite3.Connection:
    """A read-only connection that leaves no side file: a WAL database without its `-wal` file is
    opened immutable (plain read-only would create `-shm` and `-wal`)."""
    resolved = path.resolve()
    with open(resolved, "rb") as f:
        head = f.read(20)
    wal = len(head) == 20 and head[18] == 2 and head[19] == 2
    query = "?mode=ro&immutable=1" if wal and not Path(f"{resolved}-wal").exists() else "?mode=ro"
    return sqlite3.connect(f"{resolved.as_uri()}{query}", uri=True, timeout=1.0)


def same_file(path: Path) -> tuple[Any, ...]:
    """What is the same for one file reached by two names (a link, a second hard name, another spelling
    of its folder): its device and inode. Only when the file cannot be looked at, its resolved path."""
    try:
        seen = os.stat(path)
    except (OSError, ValueError):
        try:
            return ("path", str(Path(path).resolve()))
        except (OSError, RuntimeError, ValueError):
            return ("path", str(path))
    return ("file", seen.st_dev, seen.st_ino)


def places(home: Path) -> list[tuple[str, Path, Path, str]]:
    """The profiles of a Hermes home: (name, folder, database, the profile as the harness's command names
    it: "" the home's own)."""
    found = [("default", home, home / "state.db", "")] if os.path.exists(home / "state.db") else []
    try:
        # The harness keeps deleted profiles in a folder whose name starts with a dot.
        others = sorted(p for p in (home / "profiles").iterdir() if p.is_dir() and not p.name.startswith("."))
    except OSError:
        others = []
    return found + [(p.name, p, p / "state.db", p.name) for p in others]


def new_profile(name: str, folder: Path, db: Path) -> dict[str, Any]:
    return {
        "name": name,
        "folder": folder,
        "db": db,
        "problem": None,
        "rows": [],  # usage rows in the window
        "before": 0,  # tokens of rows in the window that began before it
        "fallback": 0,  # sessions in the window read from their own totals
        "no_time": 0,  # rows with no time at all
        "sessions": {},
        "job_of": {},  # session id -> job id, for every session of a scheduled run
        "runs": {},  # job id -> {root session id: start time}, runs started in the window
        "fires": None,  # per-fire rows from the harness's file; None without that file
        "first_fires": {},  # job id -> its first fire in that file, any day
        "fires_unsaid": 0,  # of those, the fires whose line does not say whether the run was silent
        "replies": {},  # root session id -> "said nothing" / "said something" / "no reply stored"
        "jobs": None,
        "skipped": collections.Counter(),
        "refusals": None,  # [(time, plan, session tag or None)] a refused call, or None without a log
        "cli": None,  # the profile as the harness's command names it: "" the home's own, None unknown
        "logs": [],
        "latest": None,  # the latest row time before the window's end, any day (None: no row)
    }


def read_db(p: dict[str, Any], start_ts: float, end_ts: float) -> None:
    """Tokens in the window and how scheduled runs tie to their jobs. Sets `problem` when it cannot."""
    # `os.path.isfile` and not `Path.is_file`: the latter raises on a folder this user may not enter
    if not os.path.isfile(p["db"]):
        closed = os.path.isdir(p["folder"]) and not os.access(p["folder"], os.X_OK)
        p["problem"] = "its folder cannot be opened" if closed else "no database (state.db)"
        return
    try:
        con = open_ro(p["db"])
    except DB_ERRORS as error:
        p["problem"] = f"the database cannot be opened ({type(error).__name__})"
        return
    try:
        _read(con, p, start_ts, end_ts)
    except sqlite3.OperationalError as error:
        locked = "locked" in str(error) or "busy" in str(error)
        p["problem"] = (
            "the database is busy (locked); try again"
            if locked
            else (f"the database cannot be read ({type(error).__name__})")
        )
    except DB_ERRORS as error:
        p["problem"] = f"the database cannot be read ({type(error).__name__})"
    finally:
        con.close()


def _read(con: sqlite3.Connection, p: dict[str, Any], start_ts: float, end_ts: float) -> None:
    have = _columns(con, "sessions")
    if not {"id", "source"} <= have:
        p["problem"] = "the database has no sessions table this reads"
        return
    wanted = ("parent_session_id", "started_at", "billing_provider", "api_call_count")
    wanted += ("input_tokens", "cache_write_tokens", "cache_read_tokens", "output_tokens")
    sessions = p["sessions"]
    for row in con.execute(f"SELECT id, source, {_pick(have, wanted)} FROM sessions"):  # noqa: S608
        if not isinstance(row[0], str):
            continue
        sessions[row[0]] = {
            "source": row[1] if isinstance(row[1], str) else "",
            "parent": row[2] if isinstance(row[2], str) else None,
            "started": _time(row[3]),
            "plan": row[4] if isinstance(row[4], str) else "",
            "calls": _num(row[5]),
            "usage": dict(zip(USAGE, (_num(v) for v in row[6:10]), strict=True)),
            "too_many": cost.too_many(*row[6:10]),
        }
    used = _columns(con, "session_model_usage")
    talked: set[str] = set()  # sessions with a conversation row that holds a count, at any time
    if {"session_id", "task", "input_tokens", "output_tokens"} <= used:
        wanted = ("billing_provider", "model", "api_call_count", "input_tokens", "cache_write_tokens")
        wanted += ("cache_read_tokens", "output_tokens", "first_seen", "last_seen")
        query = f"SELECT session_id, task, {_pick(used, wanted)} FROM session_model_usage"  # noqa: S608
        for row in con.execute(query):
            sid, task = row[0], row[1] if isinstance(row[1], str) else ""
            if not isinstance(sid, str):
                continue
            if task in CONVERSATION_TASKS:
                if all(v is None for v in row[5:9]):
                    # No count in any column (0 is a count): the row says nothing, and it does not stand
                    # in for the session's own totals, which are read below.
                    continue
                talked.add(sid)
            if cost.too_many(*row[5:9]):
                p["skipped"]["usage rows"] += 1
                continue
            started = sessions.get(sid, {}).get("started")
            last = _time(row[10])
            t = last if last is not None else started
            usage = dict(zip(USAGE, (_num(v) for v in row[5:9]), strict=True))
            _keep(p, start_ts, end_ts, t, _time(row[9]) or started, {
                "sid": sid, "task": task, "plan": row[2] if isinstance(row[2], str) else "",
                "model": row[3] if isinstance(row[3], str) else "", "calls": _num(row[4]), "usage": usage,
            })  # fmt: skip
    for sid, s in sessions.items():
        if sid not in talked and s["too_many"]:
            p["skipped"]["session totals"] += 1
            continue
        if sid in talked or not sum(s["usage"].values()):
            continue
        # No conversation row: the session's own totals are its conversation (see the module's note).
        if s["started"] is not None and start_ts <= s["started"] < end_ts:
            p["fallback"] += 1  # counted, like its tokens, only inside the page's days
        _keep(p, start_ts, end_ts, s["started"], s["started"], {
            "sid": sid, "task": "", "plan": s["plan"], "model": "", "calls": s["calls"], "usage": s["usage"],
        })  # fmt: skip
    _runs(con, p, start_ts, end_ts)


def _keep(
    p: dict[str, Any], start_ts: float, end_ts: float, t: float | None, began: float | None, row: dict
) -> None:
    if t is None:
        p["no_time"] += 1
        return
    if t < end_ts and (p.get("latest") is None or t > p["latest"]):
        p["latest"] = t
    if start_ts <= t < end_ts:
        row["t"], row["began"] = t, began
        p["rows"].append(row)
        if began is not None and began < start_ts:
            p["before"] += sum(row["usage"].values())


def _runs(con: sqlite3.Connection, p: dict[str, Any], start_ts: float, end_ts: float) -> None:
    sessions, job_of = p["sessions"], p["job_of"]
    roots: dict[str, str] = {}
    if {"request_id", "principal_id", "target_session_id"} <= _columns(con, "session_admissions"):
        for request, sid in con.execute(
            "SELECT request_id, target_session_id FROM session_admissions WHERE principal_id = ?",
            (CRON_OWNER,),
        ):
            if isinstance(request, str) and isinstance(sid, str) and request.startswith("cron:"):
                job = request[len("cron:") :].split(":", 1)[0]
                if job:
                    roots[sid] = job
    for sid in sessions:
        if sid not in roots and (m := LEGACY_RUN.fullmatch(sid)):
            roots[sid] = m[1]
    job_of.update(roots)
    root_of = {sid: sid for sid in roots}
    for sid in sessions:
        # A compressed run continues in child sessions of the same source: they belong to its run.
        chain: list[str] = []
        at: str | None = sid
        while at not in root_of and at in sessions and sessions[at]["source"] == "cron" and len(chain) < 64:
            chain.append(at)
            at = sessions[at]["parent"]
        if at is not None and at in root_of:
            for c in chain:
                root_of[c] = root_of[at]
                job_of[c] = job_of[at]
    p["root_of"] = root_of
    for sid, job in roots.items():
        started = sessions.get(sid, {}).get("started")
        if started is not None and start_ts <= started < end_ts:
            p["runs"].setdefault(job, {})[sid] = started


def read_replies(p: dict[str, Any]) -> None:
    """Without the per-fire file: each run's last stored reply, tested for the mark (never kept)."""
    runs = {sid for by in p["runs"].values() for sid in by}
    if not runs or p["problem"]:
        return
    members: dict[str, list[str]] = collections.defaultdict(list)
    for sid, root in p.get("root_of", {}).items():
        if root in runs:
            members[root].append(sid)
    last: dict[str, tuple[int, bool]] = {}
    wanted = [sid for sids in members.values() for sid in sids]
    try:
        con = open_ro(p["db"])
        try:
            if not {"id", "session_id", "role", "content"} <= _columns(con, "messages"):
                return
            for i in range(0, len(wanted), 500):
                part = wanted[i : i + 500]
                query = (
                    "SELECT session_id, id, content FROM messages WHERE role = 'assistant' "  # noqa: S608
                    f"AND session_id IN ({', '.join('?' * len(part))})"
                )
                for sid, mid, content in con.execute(query, part):
                    root = p["root_of"].get(sid)
                    usable = root and isinstance(content, str) and content.strip() and isinstance(mid, int)
                    if usable and (root not in last or mid > last[root][0]):
                        last[root] = (mid, cost.silent(content))
        finally:
            con.close()
    except DB_ERRORS:
        p["skipped"]["replies not read"] += 1
        return
    for root in runs:
        if root not in last:
            p["replies"][root] = "no reply stored"
        else:
            p["replies"][root] = "said nothing" if last[root][1] else "said something"


def read_fires(p: dict[str, Any], start_ts: float, end_ts: float) -> None:
    """`cron/usage_audit.jsonl`: the fires in the window. Lines that do not read are skipped and counted;
    a line without `response_silent` is kept, its outcome unknown unless it failed (`fires_unsaid`)."""
    path = p["folder"] / "cron" / "usage_audit.jsonl"
    if not os.path.isfile(path):
        return
    try:
        lines = cost.file_lines(path, errors="replace")
    except OSError:
        p["skipped"]["fire file not readable"] += 1
        return
    fires, first = [], None
    for line in lines:
        if not line.strip():
            continue
        try:
            row = json.loads(line)
            stamp = row["ts"] if "ts" in row else row["timestamp"]
            t = iso_time(stamp)
            job, total, error = row["job_id"], row.get("total_tokens"), row.get("error")
            says = "response_silent" in row
            silent = row["response_silent"] if says else None
            model = row["model"] if "model" in row else row.get("model_used")
            ok = isinstance(job, str) and job and (not says or isinstance(silent, bool))
            ok = ok and (total is None or (isinstance(total, int) and not isinstance(total, bool)))
            if not ok or cost.too_many(total) or not (error is None or isinstance(error, str)):
                raise TypeError
        except (ValueError, TypeError, KeyError, AttributeError, OverflowError, OSError, RecursionError):
            p["skipped"]["fire lines"] += 1
            continue
        first = t if first is None else min(first, t)
        p["first_fires"][job] = min(p["first_fires"].get(job, t), t)
        if start_ts <= t < end_ts:
            if error is not None:
                outcome = "failed"
            elif not says:
                outcome = "no reply stored"
                p["fires_unsaid"] += 1
            else:
                outcome = "said nothing" if silent else "said something"
            model = model if isinstance(model, str) and MODEL.fullmatch(model) else None
            # The file holds a run's total only: its weighted tokens are not known here (None).
            fires.append(
                {"job": job, "t": t, "tokens": total, "weighted": None, "outcome": outcome, "model": model}
                | {"took": row.get("duration_ms")}
            )
    p["fires"] = fires
    p["fires_from"] = first


def read_jobs(p: dict[str, Any], last_day: date | None = None) -> None:
    """`cron/jobs.json`: per job id its state, whether it has a pre-check, a name only if it has one, and
    the latest date its prompt names, read against the page's `last_day` (not looked for without it)."""
    path = p["folder"] / "cron" / "jobs.json"
    if not os.path.isfile(path):
        return
    try:
        top = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        p["skipped"]["jobs file"] += 1
        return
    listed = top.get("jobs") if isinstance(top, dict) else top
    if not isinstance(listed, list):
        p["skipped"]["jobs file"] += 1
        return
    jobs = {}
    for job in listed:
        if not isinstance(job, dict) or not isinstance(job.get("id"), str) or not job["id"]:
            p["skipped"]["job entries"] += 1
            continue
        schedule = job.get("schedule")
        kind = schedule.get("kind") if isinstance(schedule, dict) else None
        state = job.get("state") if isinstance(job.get("state"), str) else None
        enabled = job.get("enabled") is True
        # A record without `state` (an older harness) is taken as its `enabled` flag says.
        live = enabled and state in ("scheduled", None) and kind != "once"
        script = job.get("script") if isinstance(job.get("script"), str) else ""
        no_agent = job.get("no_agent") is True
        shadow = bool(script.strip()) and not no_agent and Path(script.strip()).name.startswith(SHADOW_PREFIX)
        gate = bool(script.strip() and not no_agent and not shadow) or any(
            isinstance(job.get(k), str) and job[k].strip() for k in ("monitor_script", "monitor_url")
        )
        if live:
            status = "live"
        elif kind == "once":
            status = "one-off"
        elif state == "completed":
            status = "finished"
        else:
            status = "paused"
        jobs[job["id"]] = {
            "status": status,
            "gate": gate,
            "shadow": shadow,
            "no_agent": no_agent,
            "name": own_name(job),
            "model": job["model"]
            if isinstance(job.get("model"), str) and MODEL.fullmatch(job["model"])
            else None,
            "latest_date": where_dates.latest(job["prompt"], last_day)
            if last_day is not None and isinstance(job.get("prompt"), str)
            else None,
        }
    p["jobs"] = jobs


def own_name(job: dict[str, Any]) -> str | None:
    """The job's name, or None when the harness made it (from the prompt, the script or the id)."""
    name = job.get("name")
    if not isinstance(name, str):
        return None
    name = " ".join(name.split())
    if not name:
        return None
    for made_from in (job.get("prompt"), job.get("script"), job.get("id")):
        if isinstance(made_from, str) and " ".join(made_from.split()).startswith(name):
            return None
    return name[:40]


def read_refusals(p: dict[str, Any]) -> None:
    """Refused calls in `logs/agent.log*`: (time of its last refused attempt, plan, the session tag of its
    line or None), one a call, its retries counted once (see the module's note). A missing log leaves
    None."""
    try:
        logs = sorted(q for q in (p["folder"] / "logs").glob("agent.log*") if os.path.isfile(q))
    except OSError:
        logs = []
    p["logs"] = logs
    if not logs:
        return
    lines: set[str] = set()  # rotated logs can overlap
    for path in logs:
        try:
            with open(path, encoding="utf-8", errors="replace") as text:
                lines.update(line for line in text if "API call failed (attempt" in line)
        except OSError:
            p["skipped"]["log files not readable"] += 1
    found: list[tuple[float, str, str | None]] = []
    # ((("session", tag) or ("thread", name)), plan) -> (last attempt number, index in `found` or None)
    calls: dict[tuple[tuple[str, str], str], tuple[int, int | None]] = {}
    # The files are read newest first: the lines go back in time order (the stamp leads each line).
    for line in sorted(lines, key=lambda line: (line[:23], line)):
        m = ATTEMPT.match(line)
        if not m:
            continue
        session = SESSION.match(line)
        if session:
            key = (("session", session[1]), m[4])
        else:
            thread = THREAD.search(line)
            key = (("thread", thread[1] if thread else ""), m[4])
        if len(m[2]) > cost.MOST_DIGITS:
            p["skipped"]["refused-call lines"] += 1
            continue
        n = int(m[2])
        last, at = calls.get(key, (0, None))
        if n == 1 or n <= last:
            at = None  # a new call
        if m[3] == "RateLimitError" or "summary=HTTP 429:" in line:
            try:
                t = iso_time(m[1])
            except (ValueError, OverflowError, OSError):
                calls[key] = (n, at)
                continue
            if at is None:
                at = len(found)
                found.append((t, m[4], session[1] if session else None))
            else:
                found[at] = (t, m[4], session[1] if session else None)
        calls[key] = (n, at)
    p["refusals"] = found


def whose(p: dict[str, Any], tag: str | None) -> tuple[str, str | None]:
    """Whose a refused call was, by the session tag of its line: (OF_JOB, the job's id) for a session of a
    scheduled run or one it went on in; OF_CHAT for a chat and for a helper a chat started; OF_ELSE for a
    task of the task board or a program (it can start again by itself); NO_TAG; else NOT_KNOWN: a session
    the database does not hold, or a helper of a scheduled run or of a session that is not recorded."""
    if tag is None:
        return NO_TAG, None
    sessions, job_of = p["sessions"], p["job_of"]
    job = job_of.get(tag)
    if job is None and tag not in sessions and (m := LEGACY_RUN.fullmatch(tag)):
        job = m[1]  # the run's id names its job, also when the run left no row
    if job is not None:
        return OF_JOB, job
    at: str | None = tag
    for _ in range(64):
        if at in job_of or at not in sessions:
            break
        source = sessions[at]["source"]
        if source in ("", "cron"):
            break
        if source != "subagent":
            return (OF_ELSE if source in NO_CHAT else OF_CHAT), None
        at = sessions[at]["parent"]
    return NOT_KNOWN, None


def board_time(value: Any) -> float | None:
    """A time of the task board in seconds: a number in seconds or milliseconds, or ISO text (no zone:
    local time). Anything else is None."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        try:
            v = float(value)
        except OverflowError:
            return None
        return _time(v / 1000 if v >= 1e11 else v)
    if isinstance(value, str):
        text = value.strip()
        try:
            return board_time(float(text))
        except ValueError:
            pass
        try:
            return iso_time(text)
        except (ValueError, OverflowError, OSError):
            return None
    return None


def read_board(path: Path, start_ts: float, end_ts: float, own: str | None = None) -> dict[str, Any]:
    """The runs of a task board's `task_runs` that started in the window: time, task id, profile and
    whether the plan refused it. `own`: the profile whose folder holds the file (its runs are that
    profile's when the table has no profile column). Never another table, never a text column."""
    found: dict[str, Any] = {"runs": [], "problem": None, "skipped": 0}
    try:
        con = open_ro(path)
    except DB_ERRORS as error:
        found["problem"] = f"the file cannot be opened ({type(error).__name__})"
        return found
    try:
        have = _columns(con, "task_runs")
        if not have:
            found["problem"] = "no task_runs table"
            return found
        task, profile, started, ended = (
            next((c for c in wanted if c in have), None)
            for wanted in (BOARD_TASK, BOARD_PROFILE, BOARD_STARTED, BOARD_ENDED)
        )
        statuses = [c for c in BOARD_STATUS if c in have]
        if task is None or started is None or not statuses or (profile is None and own is None):
            found["problem"] = "its columns are not the ones this page reads"
            return found
        picked = [task, profile or "NULL", started, ended or "NULL", *statuses]
        for row in con.execute(f"SELECT {', '.join(picked)} FROM task_runs"):  # noqa: S608
            t = board_time(row[2])
            t = t if t is not None else board_time(row[3])
            if t is None or not isinstance(row[0], str) or not row[0]:
                found["skipped"] += 1
                continue
            if start_ts <= t < end_ts:
                who = row[1] if isinstance(row[1], str) else own if profile is None else None
                refused = any(v == REFUSED_RUN for v in row[4:])
                found["runs"].append({"t": t, "task": row[0], "profile": who, "refused": refused})
    except sqlite3.OperationalError as error:
        locked = "locked" in str(error) or "busy" in str(error)
        found["runs"] = []
        found["problem"] = (
            "the file is busy (locked); try again"
            if locked
            else f"the file cannot be read ({type(error).__name__})"
        )
    except DB_ERRORS as error:
        found["runs"] = []
        found["problem"] = f"the file cannot be read ({type(error).__name__})"
    finally:
        con.close()
    return found


def read_profile(name: str, folder: Path, db: Path, start_ts: float, end_ts: float) -> dict[str, Any]:
    p = new_profile(name, folder, db)
    read_refusals(p)
    read_db(p, start_ts, end_ts)
    if p["problem"] is None:
        read_fires(p, start_ts, end_ts)
        read_jobs(p, local_day(end_ts - 1))
        if p["fires"] is None:
            read_replies(p)
    return p


# --- Counting ------------------------------------------------------------------------------------------


def tokens(row: dict[str, Any]) -> int:
    return sum(int(row["usage"].get(k) or 0) for k in USAGE)


def at_most(part: float, whole: float) -> str:
    """A share said as "up to": in whole percent, never rounded down."""
    return f"{math.ceil(100 * part / whole - 1e-9)}%" if whole else "0%"


def may_be_older(profiles: list[dict[str, Any]], since: float, until: float) -> tuple[int, int]:
    """Of the tokens dated in [since, until): those of rows that began before `since` or do not say when
    they began, and in how many sessions. The record keeps one total a session and model, dated by its last
    call, so such a row is counted whole and how much of it is older is not known."""
    old = [
        (p["number"], r)
        for p in profiles
        for r in p["rows"]
        if since <= r["t"] < until and (r["began"] is None or r["began"] < since)
    ]
    return sum(tokens(r) for _n, r in old), len({(n, r["sid"]) for n, r in old})


def column(p: dict[str, Any], row: dict[str, Any]) -> str:
    """Who asked for a row's tokens. A background row is counted only here, whatever its session."""
    if row["task"] not in CONVERSATION_TASKS:
        return BACKGROUND
    return BY_SOURCE.get(p["sessions"].get(row["sid"], {}).get("source", ""), YOU)


def plan_name(plan: str) -> str:
    return plan.strip() or NO_PLAN


def source_name(p: dict[str, Any], row: dict[str, Any]) -> str:
    """The source the agent recorded for a row's session."""
    return p["sessions"].get(row["sid"], {}).get("source", "").strip() or NO_SOURCE


def plain(name: str) -> bool:
    """Whether a recorded label (a plan, a session source, a task) may be printed as it is recorded."""
    return bool(MODEL.fullmatch(name)) and not NOT_IN_A_LABEL & set(name)


def cut(name: str) -> str:
    return name if len(name) <= LABEL_WIDTH else f"{name[:10]}~{name[-11:]}"


def words(name: str) -> str:
    """A recorded label for --with-text: whole when it is `plain`, else without its control characters
    and cut to the table's width."""
    if plain(name):
        return name
    return cut("".join(c for c in " ".join(name.split()) if c.isprintable()))


class Labels:
    """The one rule for printing a recorded label of a kind ("plan", "source" or "task"): as recorded when
    it is `plain`, else "<kind> N", numbered by tokens, largest first, the same number everywhere on one
    page; with --with-text the recorded words. `own`: the page's words for a label not recorded."""

    def __init__(self, kind: str, spent: Mapping[str, int], with_text: bool, own: str = "") -> None:
        self.kind, self.with_text, self.own = kind, with_text, own
        self.numbers: dict[str, int] = {}
        self.aliased = False  # whether the page printed an alias
        for name in sorted(spent, key=lambda name: (-spent[name], name)):
            self._number(name)

    def _number(self, name: str) -> int | None:
        if name == self.own or plain(name):
            return None
        return self.numbers.setdefault(name, len(self.numbers) + 1)

    def __call__(self, name: str) -> str:
        number = self._number(name)
        if number is None or (self.with_text and words(name)):
            return name if number is None else words(name)
        self.aliased = True
        return f"{self.kind} {number}"


AUXILIARY = "auxiliary:"
#: The background tasks the weekly receipt names: the harness's own and this add-on's check.
RECEIPT_TASKS = frozenset(cost.AUX_WORDS) | {CHECK_TASK, *CONVERSATION_TASKS} - {""}


def receipt_class(kind: str, with_text: bool) -> str:
    """A class of call of the cost record as the receipt prints it: a background task it does not know is
    `other` (all such tasks one class), with --with-text its recorded words."""
    if not kind.startswith(AUXILIARY):
        return kind if plain(kind) else (with_text and words(kind)) or "other"
    task = kind.removeprefix(AUXILIARY).strip()
    if task in RECEIPT_TASKS:
        return kind
    return f"{AUXILIARY} {(with_text and words(task)) or 'other'}"


class Found:
    """Everything on the page, as numbers. Profiles are numbered by tokens, largest first."""

    def __init__(self, profiles: list[dict[str, Any]], args: Any, window: dict[str, Any]) -> None:
        self.args, self.w = args, window
        for p in profiles:
            p["tokens"] = sum(tokens(r) for r in p["rows"])
        ok = sorted((p for p in profiles if p["problem"] is None), key=lambda p: (-p["tokens"], p["name"]))
        bad = sorted((p for p in profiles if p["problem"] is not None), key=lambda p: p["name"])
        self.read, self.bad = ok, bad
        for number, p in enumerate(ok + bad, start=1):
            p["number"] = number
        self.total = sum(p["tokens"] for p in ok)
        # Each row weighed by its own model (a row is a session's sum: no long-prompt step).
        self.weighted = sum(weighted(r["usage"], r.get("model")) for p in ok for r in p["rows"])
        self.cached = sum(int(r["usage"]["cache_read"]) for p in ok for r in p["rows"])
        self.cached_weighted = sum(
            int(r["usage"]["cache_read"]) * cache_read_weight(r.get("model")) for p in ok for r in p["rows"]
        )
        self.plans: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
        for p in ok:
            for r in p["rows"]:
                self.plans[plan_name(r["plan"])][column(p, r)] += tokens(r)
        self.jobs = [j for p in ok for j in jobs_of(p, window)]
        # How each recorded label is printed (`Labels`), numbered over the page's days.
        plans = collections.Counter({name: sum(counts.values()) for name, counts in self.plans.items()})
        plans.update({plan_name(plan): 0 for p in ok + bad for _t, plan, _tag in p["refusals"] or []})
        sources: collections.Counter = collections.Counter()
        tasks: collections.Counter = collections.Counter()
        for p in ok:
            for r in p["rows"]:
                if r["task"] in CONVERSATION_TASKS:
                    sources[source_name(p, r)] += tokens(r)
                else:
                    tasks[r["task"].strip()] += tokens(r)
        text = bool(getattr(args, "with_text", False))
        self.plan_label = Labels("plan", plans, text, NO_PLAN)
        self.source_label = Labels("source", sources, text, NO_SOURCE)
        self.task_label = Labels("task", tasks, text)


def jobs_of(p: dict[str, Any], w: dict[str, Any]) -> list[dict[str, Any]]:
    """One line per job of a profile that ran in the window: runs, outcomes, tokens, active days."""
    by_job: dict[str, int] = collections.Counter()
    by_root: dict[str, int] = collections.Counter()
    weighted_job: dict[str, float] = collections.defaultdict(float)
    weighted_root: dict[str, float] = collections.defaultdict(float)
    for r in p["rows"]:
        job = p["job_of"].get(r["sid"])
        if job is not None:
            by_job[job] += tokens(r)
            by_root[p["root_of"][r["sid"]]] += tokens(r)
            weighted_job[job] += weighted(r["usage"], r.get("model"))
            weighted_root[p["root_of"][r["sid"]]] += weighted(r["usage"], r.get("model"))
    if p["fires"] is not None:
        fires: dict[str, list[dict[str, Any]]] = collections.defaultdict(list)
        for f in p["fires"]:
            fires[f["job"]].append(f)
    else:
        fires = {
            job: [
                {"t": t, "tokens": by_root[root], "weighted": weighted_root[root], "root": root}
                | {"outcome": p["replies"].get(root, "no reply stored")}
                for root, t in runs.items()
            ]
            for job, runs in p["runs"].items()
        }
    known = p["jobs"] or {}
    out = []
    for job in sorted(set(by_job) | set(fires) | set(p["runs"])):
        info = known.get(job)
        runs = fires.get(job, [])
        starts = [f["t"] for f in runs] + list(p["runs"].get(job, {}).values())
        first = min(starts) if starts else None
        days = (w["end"] - local_day(first)).days + 1 if first is not None else 0
        count = len(runs) or len(p["runs"].get(job, {}))
        mean = by_job[job] / count if count else 0
        outcomes = collections.Counter(f["outcome"] for f in runs)
        silent = [f for f in runs if f["outcome"] == "said nothing"]
        if info is not None:
            status = info["status"]
        else:
            status = "not in the jobs file" if p["jobs"] is not None else "jobs file not read"
        out.append(
            {
                "id": job,
                "profile": p,
                "status": status,
                "gate": bool(info and info["gate"]),
                "no_agent": bool(info and info["no_agent"]),
                "shadow": bool(info and info["shadow"]),
                "name": info["name"] if info else None,
                "model": info["model"] if info else None,
                "latest_date": info["latest_date"] if info else None,
                "runs": runs,
                "count": count,
                "outcomes": outcomes,
                "tokens": by_job[job],
                "weighted": weighted_job[job],
                "silent_tokens": sum(f["tokens"] if f["tokens"] is not None else mean for f in silent),
                "days": max(days, 0),
            }
        )
    return out


def runs_file(path: Path) -> dict[str, Any]:
    """A `runs.jsonl` the cost command wrote (log-derived). Lines that do not read are skipped and counted."""
    found: dict[str, Any] = {"rows": [], "skipped": 0, "problem": None}
    try:
        lines = cost.file_lines(path)
    except (OSError, UnicodeDecodeError) as error:
        found["problem"] = f"the runs file cannot be read ({type(error).__name__})"
        return found
    for line in lines:
        try:
            row = json.loads(line)
            ok = _run_line(row)
        except (ValueError, TypeError, AttributeError):
            ok = False
        if ok:
            found["rows"].append(row)
        else:
            found["skipped"] += bool(line.strip())
    return found


def _run_line(row: Any) -> bool:
    """A line of a runs file holds what this page reads, each of the right type."""
    if not isinstance(row, dict) or not isinstance(row.get("class"), str):
        return False
    usage, day = row.get("usage"), row.get("day")
    if not isinstance(usage, dict) or not isinstance(day, str) or not re.fullmatch(r"\d{4}-\d\d-\d\d", day):
        return False
    date.fromisoformat(day)  # a day that does not exist raises ValueError
    counts = [usage.get(k, 0) for k in USAGE] + [row.get("calls", 0)]
    if not all(isinstance(v, int) and not isinstance(v, bool) and v >= 0 for v in counts):
        return False
    if cost.too_many(*counts):
        return False
    return isinstance(row.get("job", ""), str) and row.get("outcome") in (None, "nothing", "work")


def placed(path: Path) -> dict[str, int] | None:
    """Session mark -> characters placed at its start (each section's largest block, added); None
    without a readable start log."""
    try:
        lines = cost.file_lines(path)
    except (OSError, UnicodeDecodeError):
        return None
    sections: dict[str, dict[Any, int]] = collections.defaultdict(dict)
    for line in lines:
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if not isinstance(row, dict) or row.get("code") not in ("placed", "kept_last_block"):
            continue
        if cost.too_many(row.get("chars")):
            continue
        chars, mark = row.get("chars"), row.get("session")
        if isinstance(mark, str) and isinstance(chars, int) and not isinstance(chars, bool) and chars > 0:
            section = row.get("section", 1)
            section = section if isinstance(section, (int, str)) else 1
            sections[mark][section] = max(sections[mark].get(section, 0), chars)
    return {mark: sum(parts.values()) for mark, parts in sections.items()}
