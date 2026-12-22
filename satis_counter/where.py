"""Where the tokens went: one screen from a Hermes agent's own record, every profile of a home.

    python3.12 -m satis_counter.where --home ~/.hermes [--days 14] [--to DAY] [--with-text] [--all]
        [--since DAY] [--dir FOLDER] [--shadow-log FILE]
    python3.12 -m satis_counter.where --state-db FILE [--state-db FILE ...]
    python3.12 -m satis_counter.where --runs FILE [--runs FILE ...] --all
    python3.12 -m satis_counter.where --sample [--with-text]
    python3.12 -m satis_counter.where --home ~/.hermes --json [same arguments] (one JSON object)
    python3.12 -m satis_counter.where --home ~/.hermes --ask N (cut N as a message to paste to your agent)
    python3.12 -m satis_counter.where --home ~/.hermes --share (the page's numbers, safe to paste in public)

It calls no model and uses no network. For every profile of a home (the home itself and each
`profiles/<name>/`; a folder whose name starts with a dot is not a profile) it reads, read-only:
the database `state.db` (the tokens), `cron/usage_audit.jsonl` and `cron/jobs.json` (the jobs),
`logs/agent.log*` (only the calls a plan refused, one call counted once by its session; with `--all`
also each session's first call) and, with `--all`, the start log of `place`. Of the home it reads the
task board `kanban.db` (and one in a profile's folder): only `task_runs`, never a title or a summary.
It writes nothing unless `--dir` is given; then the page, as printed, goes to `<dir>/where/`, with a
record for the next page (`last.json`: per job a salted hash of its id, its short id, its state and
its tokens a day; no name), and the page says what changed since the last record.

The page: who is refused by their plan now, what keeps retrying against that plan (task-board tasks
started again and again, live jobs), one sentence to say to whoever runs the machine and the exact
commands for that person (a job is named for pausing only when the record ties it to the refusal); the
tokens a day per plan over the last 3 days, split by who asked for them (you typing, handed on,
scheduled, on its own); what could be cut (a job that does not run daily is said per run); a few words.
`--all` adds the rest.

A pre-check is offered for a job that was mostly silent over the window and whose silent runs, at least
three in the last 14 days, called only tools that read (`where_quiet`; the names of the tools, never
what they were given): a run that sent nothing may still have done its work. What it would have saved
is a replay of that rule over the last 14 and 30 days. A job whose silent runs wrote, sent or ran
something, one that said something in half or more of its runs in the last 3 days (four or more), one
that failed more often than it ran quietly, and one whose instructions name a date in the next 14 days
is named after the cuts instead. The figure a day is the lower of two: that of the replay, and that of
the last 3 days. Of a job's instructions only the dates are read, without a model: a cut says whether
they name any and whether the latest is past or later; the date itself only with `--with-text`.

Job names, profile names and task ids not of the harness's shape are your words: they are printed only
with `--with-text`. No path, title, prompt or reply is printed; a model name only as the per-fire file
records the model a job ran on. A plan, a session source and a task are printed as the agent recorded them
only in the shape of a plain name (`where_read.Labels`); any other is `plan 1`, `source 1`, `task 1`.
"""

from __future__ import annotations

import sys

if __name__ == "__main__" and sys.version_info < (3, 11):
    # Any Python 3 reads this far, so an old `python3` gets one line and no traceback
    # (everything below needs 3.11 or later).
    sys.stderr.write(
        "satis_counter.where: not run: Python %d.%d; this command needs 3.11 or later "  # noqa: UP031
        "(run it as `/full/path/to/pythonX.Y -m satis_counter.where ...` with a newer Python)\n"
        % sys.version_info[:2]
    )
    sys.exit(2)

import argparse
import collections
import contextlib
import itertools
import json
import os
import re
import statistics
import time
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from . import cost, shadow, started
from . import where_dates as dates
from . import where_last as last
from . import where_quiet as quiet
from . import where_read as rd
from .weights import note, share, weighted

#: Refusals: an agent is "refused now" with a refusal in the last 24 hours and the last under 6 hours ago.
RECENT, NOW = 24 * 3600, 6 * 3600
#: The rules for a cut. A silent job: at least 10 runs that ended (not failed), at least 80% sent nothing
#: (over the whole window: the evidence). Then `where_quiet`'s rule on what those runs did.
GATE_MIN_RUNS, GATE_SHARE = 10, 0.8
#: Spoke lately: with at least this many runs that ended in the last CUT_DAYS days, of which this
#: share or less said nothing, such a job is no cut: its work may have started. Both numbers are chosen
#: (from one real job), not measured.
LATE_MIN_RUNS, LATE_SHARE = 4, 0.5
#: From this share on, the page says how much of its last CUT_DAYS days may be older (`rd.may_be_older`).
#: Chosen, not measured: under it the sentence would change no reading.
OLDER_SHARE = 0.1
#: At most this many jobs that spoke lately are named after the cuts (`--json` lists every one).
SPOKE = 2
CUTS = 3
#: Whether a spend is still happening, and what a trade takes, is counted over the last 3 days up to the
#: window's end (or now), never over the whole window: a spend that stopped is no cut. What a pre-check
#: could have saved is a replay over 14 days (`where_quiet`).
CUT_DAYS = 3
#: About zero: under 1% of the home's own tokens a day over those days. No cut is offered under it.
CUT_FLOOR = 0.01
#: Under the jobs of an agent refused now that the record does not tie to the refusal (`tied_jobs`).
NO_PAUSE = "Whether {which} ran into the plan is not known, so no command to pause {them} is printed."
#: In place of the jobs: every refused call was a chat's or its helper's, and no task was refused.
OTHER_WORK = (
    "The refused calls came from other work of this agent (chats, helpers): nothing scheduled keeps retrying."
)
#: Above the jobs: a refused call has no session tag and no job is tied. `{calls}`: "" or "for N of the M ".
NO_SESSION = "Which of its work was refused is not known{calls} (the log names no session)."
#: At most this many live jobs are named for each agent refused now.
FIRING = 3
#: Pausing a job: the harness's own command, with the job's exact id (see `where_read`'s note);
#: printed only for an id and a profile id of the shape the harness takes.
PAUSE = "hermes cron pause"
CRON_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")
PROFILE_ID = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")
COLD_BELOW = 0.75
CHARS_A_TOKEN = 4
MAX_PLANS = 6
BLOCK = "hermes kanban block"
UNBLOCK = "hermes kanban unblock"
#: A task id of the harness's shape ("t_" and 8 hex digits); another id is printed only with --with-text.
TASK_ID = re.compile(r"t_[0-9a-f]{8}")
#: A job is daily when it ran on at least this many of the last CUT_DAYS days (fewer at the window's start).
DAILY_DAYS = 2
#: The printed names of the four kinds (the counters keep `rd.COLUMNS`).
HEADS = {rd.YOU: "you typing", rd.AGENTS: "handed on", rd.SCHEDULED: "scheduled", rd.BACKGROUND: "on its own"}
#: At most this many agents refused now are named on the first page.
SHOWN = 3
WIDTH = 100
#: The documented shape of `--json`; keys are only added within a version.
SCHEMA = "satis.where/1"
#: The keys of the four kinds, in `rd.COLUMNS` order.
KIND_KEYS = ("you_typing", "agents_for_agents", "scheduled", "background")
#: The keys of a cut that `--json` gives as they are.
CUT_COUNTS = ("said_nothing", "runs_ended", "said_nothing_all_days", "runs_ended_all_days", "model")
#: The documented switch for the background review: `agent/background_review.py:319` reads it,
#: `hermes_cli/config_defaults.py:786-796` sets it on, and the harness's memory guide documents it
#: ("Disabling automatic reviews": automatic reviews stop, `/refine` still works).
REVIEW_SETTING = "auxiliary.background_review.enabled"
#: A cut's sentence when its job's instructions name dates, by the class of the latest one
#: (`where_dates`); `{latest}` is that date, only with --with-text.
DATES_SAID = {
    "past": "Its instructions name dates, all past{latest}: if they say when it should stay silent, that "
    "rule is the pre-check, and no model is needed.",
    "later": "Its instructions name dates{latest}: if they say when it should stay silent, that rule can be "
    "the pre-check, with no model.",
}
#: The same under a trade: no pre-check is proposed there, so the sentence does not speak of silence.
TRADE_DATES_SAID = {
    "past": "Its instructions name dates, all past{latest}: check that the job is still wanted.",
    "later": "Its instructions name dates{latest}.",
}
#: The line for a job that is no cut, and no trade, because its latest date is "soon".
ENDS_SOON = (
    "{job}: its instructions name a date in the next 14 days{latest}. A job about to end is not offered as a "
    "cut."
)
#: Under the first cut that suggests a pre-check (once only): try it in shadow first. The sentence
#: (what a pre-check is, as the harness's cron docs define it, and the command that writes one), wrapped
#: to the page's width; then the command a person runs first (`wrap`, as the counter's guide says),
#: whole on its own line even when the job's id takes it past the page's width; the cut's job id is
#: filled in, the pre-check is the person's own. `wrap` puts the wrapper in the counter's folder.
SHADOW_HINT = (
    "Try it in shadow first (it stops no run). A pre-check is a script whose last printed line is "
    '{"wakeAgent": false} to skip a run; python3.12 -m satis_counter.shadow starter writes one for you. '
    "With yours in place of YOUR_CHECK.py:"
)
SHADOW_COMMAND = "python3.12 -m satis_counter.shadow wrap --job {job} --check YOUR_CHECK.py"
SHADOW_NOW = (
    "Its pre-check runs in shadow now: satis_counter.shadow report --home {home} shows what it would skip."
)
#: The same three for a page started by the installed entry point (`started`): each command is a `uvx`
#: line, whole on its own line, so the sentences end before it.
UVX_HINT = (
    "Try it in shadow first (it stops no run). A pre-check is a script whose last printed line is "
    '{"wakeAgent": false} to skip a run. The starter writes one for you; its options:'
)
UVX_WRAP = "With yours in place of YOUR_CHECK.py:"
UVX_NOW = (
    "Its pre-check runs in shadow now. To see what it would skip, with the wrapper's log in place of "
    "SHADOW_LOG and the job's cron/usage_audit.jsonl in place of AUDIT_FILE:"
)


class WhereError(ValueError):
    """A wrong argument: the message says which, never a path."""


# --- Reading -------------------------------------------------------------------------------------------


def homes_of(args: argparse.Namespace) -> list[str]:
    """The Hermes homes to read, for both readers: ~/.hermes when nothing was named."""
    return args.home or ([] if args.state_db or args.runs else ["~/.hermes"])


class NoHome(WhereError):
    """The home is no folder. One plain line, for every command that reads a home."""

    def __init__(self) -> None:
        super().__init__("--home is not a folder (the default is ~/.hermes; give your Hermes home)")


def instead() -> list[str]:
    """Under that refusal, for the token page only: what the person can run instead. Whether Claude Code's
    folder of sessions is there is looked at; nothing in it is opened."""
    lines = ["Nothing was read. In place of --home you can give:"]
    if os.path.isdir(os.path.expanduser("~/.claude/projects")):  # False too when it may not be looked at
        lines.append(
            "  --reader claude-code --projects '~/.claude/projects/*'   (Claude Code's sessions, found here)"
        )
    return [*lines, "  --sample   (a made-up agent's page)"]


def read(args: argparse.Namespace, start_ts: float, end_ts: float) -> tuple[list[dict[str, Any]], int]:
    """Every profile asked for, read or with the reason it was not; and how many were reached twice."""
    # (name, folder, database, the profile as the harness's command names it: "" the home's own)
    places: list[tuple[str, Path, Path, str | None, Path | None]] = []
    for home in homes_of(args):
        home = Path(home).expanduser()
        if not home.is_dir():
            raise NoHome
        found = [(*place, home) for place in rd.places(home)]
        if not found:
            raise WhereError("--home holds no state.db and no profiles/<name>/ folder")
        places += found
    for db in args.state_db or []:
        db = Path(db).expanduser()
        places.append((db.parent.name or "state.db", db.parent, db, None, None))
    profiles, seen, twice = [], set(), 0
    for name, folder, db, cli, home in places:
        key = rd.same_file(db)
        if key in seen:
            twice += 1  # the same database reached by two routes or two names is read once
            continue
        seen.add(key)
        profiles.append(rd.read_profile(name, folder, db, start_ts, end_ts))
        profiles[-1]["cli"] = cli
        profiles[-1]["home"] = _resolved(home) if home is not None else None
    return profiles, twice


def _resolved(path: Path) -> Path:
    try:
        return path.resolve()
    except (OSError, RuntimeError):
        return path


def linked_profiles(found: rd.Found) -> int:
    """How many of the profiles counted are reached in their home by a link to a folder outside it."""
    named = [p for p in found.read if p.get("home") is not None and p["cli"]]
    return sum(not _resolved(p["folder"]).is_relative_to(p["home"]) for p in named)


def read_boards(
    args: argparse.Namespace, profiles: list[dict[str, Any]], start_ts: float, end_ts: float
) -> dict[str, Any] | None:
    """The task board of each home (and a `kanban.db` in a profile's folder), read-only; None without
    a home. A run's agent: the profile of the same home its `profile` names, else None. A problem is
    (the profile whose folder holds the file, or None for the home's own file; the reason). The runs go
    back a day more than the page, so that they hold the last 24 hours whatever `--days` is."""
    homes = homes_of(args)
    if not homes:
        return None
    since = min(start_ts, time.time()) - RECENT
    board: dict[str, Any] = {"runs": [], "files": 0, "problems": [], "named": 0, "skipped": 0}
    seen: set[Path] = set()
    for home in homes:
        home = _resolved(Path(home).expanduser())
        mine = [p for p in profiles if p.get("home") == home]
        files = [(home / rd.BOARD, None)]
        files += [(p["folder"] / rd.BOARD, p) for p in mine if p["cli"] != ""]
        existing = 0
        for path, owner in files:
            if not os.path.isfile(path):
                continue
            existing += 1
            key = _resolved(path)
            if key in seen:
                continue
            seen.add(key)
            got = rd.read_board(path, since, end_ts, own=owner["name"] if owner else None)
            if got["problem"] is not None:
                board["problems"].append((owner, got["problem"]))
                continue
            board["files"] += 1
            board["skipped"] += got["skipped"]
            by_name = {p["name"]: p for p in mine}
            board["runs"] += [run | {"agent": by_name.get(run["profile"])} for run in got["runs"]]
        if not existing:
            board["problems"].append((None, "no kanban.db"))
        with contextlib.suppress(OSError):
            board["named"] += sum(1 for q in (home / "kanban" / "boards").iterdir() if q.is_dir())
    return board


# --- What could be cut ---------------------------------------------------------------------------------


def recent(w: dict[str, Any]) -> tuple[float, float, float]:
    """The last CUT_DAYS days of the window, as hours back from its end or from now: (from, to, days).
    Not calendar days: a morning's page would count today's few hours as a day of its own, and nights
    are quiet, so every "a day" figure came out low."""
    since = max(w["start_ts"], w["now"] - CUT_DAYS * 86400)
    return since, w["now"], max(w["now"] - since, 0) / 86400


def lately(w: dict[str, Any]) -> str:
    """The days `recent` counts over, in the page's words: "last 3 days", and on a page of fewer days
    those ("last 2 days", "last day"): such a page has no third day to speak of."""
    n = min(CUT_DAYS, w["days"])
    return f"last {n} days" if n != 1 else "last day"


def calendar_days(w: dict[str, Any]) -> int:
    """The calendar days the last CUT_DAYS days touch (3 when the window ends at midnight, 4 when it
    ends at "now" in the middle of a day, fewer at the window's start)."""
    since, until, _days = recent(w)
    if until <= since:
        return 0
    return (rd.local_day(until - 1) - rd.local_day(since)).days + 1


def ran_days(j: dict[str, Any], w: dict[str, Any]) -> int:
    """Distinct local days with a run of the job in the last CUT_DAYS days."""
    since, until, _days = recent(w)
    return len({rd.local_day(f["t"]) for f in j["runs"] if since <= f["t"] < until})


def daily(j: dict[str, Any], w: dict[str, Any]) -> bool:
    """A job that ran on at least DAILY_DAYS of the last CUT_DAYS days: only such a job gets "a day"."""
    return ran_days(j, w) >= min(DAILY_DAYS, calendar_days(w))


def in_last_day(w: dict[str, Any], t: float) -> bool:
    """Whether `t` is in the last 24 hours: from 24 hours before the page's "now", up to and without it."""
    return w["now"] - RECENT <= t < w["now"]


def refused_lately(found: rd.Found) -> set[int]:
    """The profiles (by `id`) with a refused call in the last 24 hours."""
    return {
        id(p)
        for p in found.read + found.bad
        if p["refusals"] and any(in_last_day(found.w, t) for t, _plan, _tag in p["refusals"])
    }


def unsaid(found: rd.Found) -> list[dict[str, Any]]:
    """The live jobs with more than half of their runs on per-fire lines that do not say whether the run
    was silent. In a profile with a per-fire file, "no reply stored" has no other reason."""
    return [
        j
        for j in found.jobs
        if j["status"] == "live"
        and j["profile"]["fires"] is not None
        and j["outcomes"]["no reply stored"] * 2 > len(j["runs"])
    ]


def cut_items(
    found: rd.Found, named: frozenset[int] = frozenset(), spoke: list[dict[str, Any]] | None = None
) -> list[dict[str, Any]]:
    """What `cuts` words, as numbers: kind, job (the job's record), tokens a day saved or taken, the
    same weighed by list price (`weights`) and as a share of the home's weighed tokens a day over the
    same days (`share_of_cost`), the counts behind it, the model and the class of the latest date its
    job's instructions name (`names_dates`); in the order `cuts` gives. `spoke`: as `_cuts` takes it."""
    return [item for item, _text in _cuts(found, named, spoke)]


def cuts(
    found: rd.Found, named: frozenset[int] = frozenset(), picked: list[dict[str, Any]] | None = None
) -> list[tuple[float | None, str]]:
    """What could be cut: (tokens a day, the whole line), the pre-checks largest share of the home's cost
    first (ties: the most tokens), then the largest routine job as a trade (no saving: None). A
    pre-check's figure is the replay of `where_quiet`: what the job's runs that sent nothing and only read
    cost, a day of the last 14 or of the last CUT_DAYS, the lower (`where_quiet.rates`); whether it is
    still happening, and the trade, are from the last CUT_DAYS days; `named`: jobs already named under the
    refusals. A job that did not run daily is worded per run. `picked`, when given, gets the job of each
    cut, in the same order."""
    got = _cuts(found, named)
    if picked is not None:
        picked.extend(item["job"] for item, _text in got)
    return [(item["saves_a_day"], text) for item, text in got]


def _cuts(
    found: rd.Found,
    named: frozenset[int],
    spoke: list[dict[str, Any]] | None = None,
    acted: list[dict[str, Any]] | None = None,
) -> list[tuple[dict[str, Any], str]]:
    """The cuts, each with its words. `spoke`, when given, gets the jobs that are no cut only because
    they spoke lately, with their counts, the most tokens a day first; `acted` the same way those that
    are none because their instructions name a date soon, because they mostly fail, because their pre-check
    in shadow says so, or because too few of their silent runs only read (or can be read): `reason`, the
    page's sentence (`text`) and the `replay` (None: not read, or it would have been the trade)."""
    w = found.w
    since, until, days = recent(w)
    if days <= 0:
        return []
    home = sum(rd.tokens(r) for p in found.read for r in p["rows"] if since <= r["t"] < until) / days
    # The home's tokens a day weighed by list price, over the same days: what a cut's share is of.
    rows = [r for p in found.read for r in p["rows"] if since <= r["t"] < until]
    home_weighted = sum(weighted(r["usage"], r.get("model")) for r in rows) / days
    floor = max(CUT_FLOOR * home, 1)
    spend = quiet.spending(found.read, since, until)
    spent, spent_weighted = spend["spent"], spend["spent_weighted"]
    quiet.attach(found)

    def share_of(replay: dict[str, Any]) -> float | None:
        """What the replay's runs were of the home's weighed tokens, over the same days: those the replay
        holds of the job and the page has read of the home."""
        start = max(w["start_ts"], until - replay["days_held"] * 86400)
        used = (r for p in found.read for r in p["rows"] if start <= r["t"] < until)
        whole = sum(weighted(r["usage"], r.get("model")) for r in used)
        part = sum(f["own"][1] for f in replay["quiet"] if f["t"] >= start)
        # the same numbers added in another order can differ in the last digit: that is the whole, not more
        return min(part / whole, 1.0) if whole and part <= whole * (1 + 1e-9) else None

    def of_cost(a_day: float | None, whole: float) -> float | None:
        return None if a_day is None or not whole else a_day / whole

    def cost_said(part: float | None) -> str:
        return "" if part is None else f"About {share(part, 1)} of this home's cost a day. "

    def refuse(j: dict[str, Any], reason: str, text: str, replay: dict[str, Any] | None) -> None:
        item = {"job": j, "reason": reason, "text": text, "replay": replay}
        acting.append((spent[(id(j["profile"]), j["id"])], item))

    out: list[tuple[float | None, str, dict[str, Any]]] = []
    items: dict[int, dict[str, Any]] = {}
    talking: list[tuple[float, dict[str, Any]]] = []
    acting: list[tuple[float, dict[str, Any]]] = []
    taken = set(named)
    for j in found.jobs:
        told = j["outcomes"]["said nothing"] + j["outcomes"]["said something"]
        silent_all = j["outcomes"]["said nothing"]
        if j["status"] != "live" or not j["days"] or told < GATE_MIN_RUNS or silent_all < GATE_SHARE * told:
            continue
        if j["no_agent"]:
            continue  # it runs a script only now: no model is called, so there is nothing to save
        late = [f for f in j["runs"] if since <= f["t"] < until]
        silent = [f for f in late if f["outcome"] == "said nothing"]
        if quiet.runs_cost(silent, late, j, spend)[0] / days < floor:
            continue  # it has stopped, or nearly
        taken.add(id(j))
        q = len(silent)
        t = sum(1 for f in late if f["outcome"] in ("said nothing", "said something"))
        key = (id(j["profile"]), j["id"])
        if t >= LATE_MIN_RUNS and q <= LATE_SHARE * t:
            counted = {"quiet": silent_all, "told": told, "recent_quiet": q, "recent_told": t}
            talking.append((spent[key], {"job": j} | counted))
            continue  # it spoke lately: no cut of any kind
        # The rule and its forecast: the runs that sent nothing and only read, replayed (`where_quiet`).
        both = quiet.replays(j, until)
        replay = both[0] if both else None
        if ends_soon(found, j):
            refuse(j, "ends_soon", ends_said(found, j), replay)
            continue
        # A pre-check that ran in shadow was tried on this very job: what it did decides.
        if tried := shadow_refuses(found, j):
            refuse(j, tried[0], f"{upper(found_job(found, j))}: {tried[1]} Not offered as a cut.", replay)
            continue
        if both is None:
            unread = {"days": w["days"], "runs_ended": told, "only_read": 0, "acted": 0, "unseen": silent_all}
            refuse(j, "not_read", quiet.refused_said(unread, upper(found_job(found, j))), None)
            continue
        replay, longer = both
        # Too few that only read, and more silent runs than failed ones: refused below for what those runs
        # did. "Mend the failures" would be the wrong advice for one failure beside a dozen working runs.
        silent_runs = replay["only_read"] + replay["acted"] + replay["unseen"]
        worked = replay["only_read"] < quiet.QUIET_MIN and replay["failed"] <= silent_runs
        if replay["failed"] > replay["only_read"] and not worked:
            refuse(j, "mostly_fails", quiet.fails_said(replay, upper(found_job(found, j))), replay)
            continue
        rate = quiet.rates(replay, since, until, days)
        save = rate["a_day"]
        still = replay["last_quiet"] is not None and replay["last_quiet"] >= since
        if replay["only_read"] < quiet.QUIET_MIN or not still or save < floor:
            if replay["acted"] or replay["unseen"] or replay["only_read"] < quiet.QUIET_MIN:
                reason = "silent_work" if replay["acted"] else "not_read" if replay["unseen"] else "too_few"
                refuse(j, reason, quiet.refused_said(replay, upper(found_job(found, j))), replay)
            continue
        part = share_of(replay)
        ask = asking(found, [j["profile"]])
        said_rate = rate if daily(j, w) else None
        text = quiet.saved_said(replay, longer, found_job(found, j), said_rate, short) + cost_said(part)
        counts = {
            "said_nothing": q,
            "runs_ended": t,
            "said_nothing_all_days": silent_all,
            "runs_ended_all_days": told,
        }
        if said := dates_said(found, j):
            text += f"{said} "
        text += "This is the most a pre-check could have saved: it has to tell these runs beforehand. "
        text += quiet.tools_said(replay) + " "
        if j["gate"]:
            text += f"Its pre-check lets these runs through: {lower(ask)} to tighten it."
        else:
            text += f"{ask} to add a pre-check to this job so it wakes the model only when there is "
            text += "something to say. If only the model can tell (it searches and judges itself), "
            text += "a pre-check cannot help: run the job less often, or name the sources it should read."
        out.append((save, text, j))
        items[id(j)] = {
            "kind": "tighten_pre_check" if j["gate"] else "add_pre_check",
            "job": j,
            "saves_a_day": save,
            "takes_a_day": None,
            "saves_weighted_a_day": rate["weighted_a_day"],
            "takes_weighted_a_day": None,
            "share_of_cost": part,
            **counts,
            "replay": replay,
            "replay_long": longer,
            "rate": rate,
            "model": None,
            "model_from": None,
            # said a run (the job does not run daily): what a quiet run of the replay cost
            "a_run": None if said_rate is not None else replay["tokens"] / replay["only_read"],
            "names_dates": dates.named_as(j["latest_date"], w["end"]),
        }
    # The largest share of the home's cost first, as the heading says; ties by weighed tokens, then tokens.
    out.sort(
        key=lambda item: (
            -(items[id(item[2])]["share_of_cost"] or 0),
            -items[id(item[2])]["saves_weighted_a_day"],
            -(item[0] or 0),
        )
    )
    routine = [
        (spent[(id(j["profile"]), j["id"])] / days, j)
        for j in found.jobs
        if j["status"] == "live"
        and id(j) not in taken
        and not j["no_agent"]
        # a job that mostly fails needs mending, not a smaller model
        and j["outcomes"]["failed"] * 2 <= len(j["runs"])
    ]
    routine = [(a_day, j) for a_day, j in routine if a_day >= floor]
    # A job about to end is no trade either: it is named as not offered, and the next largest is looked at.
    while (trade := largest_routine(routine, w)) is not None and ends_soon(found, trade[3]):
        gone = trade[3]
        refuse(gone, "ends_soon", ends_said(found, gone), None)
        routine = [(a_day, j) for a_day, j in routine if j is not gone]
    for given, met in ((spoke, talking), (acted, acting)):
        if given is not None:
            met.sort(key=lambda item: (-item[0], item[1]["job"]["id"]))
            given.extend(item for _tokens, item in met)
    if trade is not None:
        takes, a_day, a_run, j = trade
        models = collections.Counter(f.get("model") for f in j["runs"] if since <= f["t"] < until)
        models.pop(None, None)
        # The model a run's own line names is the one it ran on. The job's setting says only what the job
        # is set to now: its runs may have been on another, so the page says it as that (`model_said`).
        model = models.most_common(1)[0][0] if models else j.get("model")
        model_from = "run" if models else "setting" if model else None
        ask = asking(found, [j["profile"]])
        # A trade worded per run has no figure a day (None), so no share either.
        takes_weighted = spent_weighted[(id(j["profile"]), j["id"])] / days if a_day is not None else None
        part = of_cost(takes_weighted, home_weighted)
        items[id(j)] = {
            "kind": "smaller_model",
            "job": j,
            "saves_a_day": None,
            "takes_a_day": a_day,
            "saves_weighted_a_day": None,
            "takes_weighted_a_day": takes_weighted,
            "share_of_cost": part,
            "said_nothing": None,
            "runs_ended": None,
            "said_nothing_all_days": None,
            "runs_ended_all_days": None,
            "replay": None,
            "replay_long": None,
            "rate": None,
            "model": model,
            "model_from": model_from,
            "a_run": a_run,
            "names_dates": dates.named_as(j["latest_date"], w["end"]),
            "takes": takes,  # the page's words for it, a day or a run
        }
        said = dates_said(found, j, trade=True)
        text = (
            f"A trade, not a saving: {found_job(found, j)}, the largest routine job, {takes}"
            f"{model_said(items[id(j)])}. {cost_said(part)}{f'{said} ' if said else ''}"
            f"{SMALLER_UNKNOWN if model_from == 'setting' else SMALLER} "
            f"To try it, {lower(ask)} to run this job on a smaller model."
        )
        out.append((None, text, j))
    return [(items[id(j)], text) for _save, text, j in out]


#: A trade's sentence on price. The second: the model is known only from the job's setting, so what its
#: runs cost against any other model is not promised.
SMALLER = "A smaller model would cost less a run, at the risk of worse work: your call."
SMALLER_UNKNOWN = (
    "Which model its runs used is not recorded, so the page does not say what another would cost: your call."
)


def model_said(item: dict[str, Any]) -> str:
    """After what a trade takes: the model its runs were on, when a run's own line gave it; the model the
    job is set to now, said as that, when only the jobs file names one; else nothing."""
    if not item["model"]:
        return ""
    return f", set to {item['model']} now" if item["model_from"] == "setting" else f" on {item['model']}"


def largest_routine(
    routine: list[tuple[float, dict[str, Any]]], w: dict[str, Any]
) -> tuple[str, float | None, float | None, dict[str, Any]] | None:
    """The trade among these jobs (tokens a day, job): the page's words for what it takes, its tokens a day
    (None when it is worded per run), its tokens a run (None when it is worded per day) and the job. The
    largest that runs daily; when none does, the one
    that takes the most a run."""
    since, until, days = recent(w)
    every_day = [(a_day, j) for a_day, j in routine if daily(j, w)]
    if every_day:
        a_day, j = max(every_day, key=lambda item: (item[0], item[1]["id"]))
        return f"takes {short(a_day)} tokens a day ({lately(w)})", a_day, None, j
    per_run = []
    for a_day, j in routine:
        r = sum(1 for f in j["runs"] if since <= f["t"] < until)
        if r:
            per_run.append((a_day * days / r, r, j))
    if not per_run:
        return None
    a_run, r, j = max(per_run, key=lambda item: (item[0], item[2]["id"]))
    takes = (
        f"takes about {short(a_run)} tokens a run ({r:,} run{'s' * (r != 1)} in the {lately(w)}, "
        f"{j['count']:,} in these {w['days']} days)"
    )
    return takes, None, a_run, j


def shadow_tally(found: rd.Found, j: dict[str, Any]) -> dict[str, Any] | str | None:
    """With --shadow-log: the job's ticks set against its runs (`shadow.tally`), or why they cannot be;
    None without a tick of the job. The log names a job by its id only."""
    w = found.w  # a tick outside the page's days has no run here: it would read as one without a run
    ticks = [t for t in getattr(found, "ticks", None) or [] if w["start_ts"] <= t["t"] < w["end_ts"]]
    mine = [t for t in ticks if t["job"] == j["id"]]
    if not mine:
        return None
    if sum(other["id"] == j["id"] for other in found.jobs) > 1:
        return "more than one agent of this home has a job with this id"
    for p in found.bad:  # its database did not read, so neither was its jobs file
        other = rd.new_profile(p["name"], p["folder"], p["db"])
        rd.read_jobs(other)
        if j["id"] not in (other["jobs"] or {}):
            continue
        return "an agent of this home that could not be read has a job with this id too"
    if j["profile"]["fires"] is None:
        return "no per-fire file"
    return shadow.tally(mine, j["runs"])


def shadow_refuses(found: rd.Found, j: dict[str, Any]) -> tuple[str, str] | None:
    """Why the job's pre-check in shadow says it is no cut (a reason, a sentence), else None: it would
    have silenced a run that said something, or, over the runs a verdict needs, it skipped none."""
    t = shadow_tally(found, j)
    if not isinstance(t, dict):
        return None
    if t["said_skipped"]:
        return "shadow_silences", f"its pre-check in shadow ({t['ticks']:,} ticks): {shadow.verdict(t)}."
    if t["paired"] >= shadow.MIN_TICKS and not t["skipped"]:
        said = f"its pre-check in shadow would have skipped 0 of {t['paired']:,} runs, so it saves nothing."
        return "shadow_skips_none", said
    return None


def ends_soon(found: rd.Found, j: dict[str, Any]) -> bool:
    """Whether the latest date the job's instructions name is within the next 14 days."""
    return dates.named_as(j["latest_date"], found.w["end"]) == "soon"


def latest_said(found: rd.Found, j: dict[str, Any]) -> str:
    """The latest date the job's instructions name, in brackets: only with --with-text."""
    return f" (the latest {j['latest_date'].isoformat()})" if found.args.with_text else ""


def ends_said(found: rd.Found, j: dict[str, Any]) -> str:
    """The line for a job that is not offered because it may be about to end."""
    return ENDS_SOON.format(job=upper(found_job(found, j)), latest=latest_said(found, j))


def dates_said(found: rd.Found, j: dict[str, Any], *, trade: bool = False) -> str:
    """The sentence of a cut (or a trade) whose job's instructions name dates, else ""; the latest date
    itself only with --with-text. Never "soon": such a job is neither (`ends_soon`)."""
    said = dates.named_as(j["latest_date"], found.w["end"])
    if said is None:
        return ""
    return (TRADE_DATES_SAID if trade else DATES_SAID)[said].format(latest=latest_said(found, j))


def spoke_said(found: rd.Found, item: dict[str, Any]) -> str:
    """The line for a job that is no cut because it spoke lately (an item of `_cuts`' `spoke`)."""
    q, t = item["recent_quiet"], item["recent_told"]
    return (
        f"{upper(found_job(found, item['job']))} was mostly silent over these {found.w['days']} days "
        f"({item['quiet']:,} of {item['told']:,} runs) but said something in {t - q:,} of its last {t:,}: "
        "not offered as a cut. It may have started to be useful."
    )


def cache_cost_line(cached: float, total: float, all_weighted: float, read: float) -> list[str]:
    """Under the split of tokens by kind: the cache reads' share of the tokens and of their weighed cost
    (`weights`; `read`: the cache reads already weighed, each by its own model); no line when the weighed
    total is 0."""
    if not all_weighted or not total:
        return []
    return [
        f"  Cache reads are {share(cached, total)} of these tokens and, weighted by list price, "
        f"{share(read, all_weighted)} of their cost."
    ]


def refused_calls(n: int) -> str:
    """The count with its noun: 1 refused call, 2 refused calls."""
    return "1 refused call" if n == 1 else f"{n:,} refused calls"


def recent_refusals(found: rd.Found) -> list[tuple[dict[str, Any], str, int, float]]:
    """(profile, plan, refused calls in the last 24 hours, seconds since the last), the ones refused now
    first, then the most refused, then by agent number."""
    now = found.w["now"]
    recent = []
    for p in found.read + found.bad:
        if p["refusals"] is None:
            continue
        by_plan: dict[str, list[float]] = collections.defaultdict(list)
        for t, plan, _tag in p["refusals"]:
            if in_last_day(found.w, t):
                by_plan[plan].append(t)
        for plan, stamps in by_plan.items():
            recent.append((p, plan, len(stamps), now - max(stamps)))
    recent.sort(key=lambda item: (item[3] >= NOW, -item[2], item[0]["number"]))
    return recent


def board_starts(found: rd.Found, p: dict[str, Any]) -> list[tuple[str, int, int, list[float]]]:
    """The task-board tasks of agent `p` with a refused start in the last 24 hours: (task id, starts,
    refused starts, start times), most refused first, then by id."""
    board = found.w.get("board")
    if not board:
        return []
    by: dict[str, list[tuple[float, bool]]] = collections.defaultdict(list)
    for run in board["runs"]:
        if run["agent"] is p and in_last_day(found.w, run["t"]):
            by[run["task"]].append((run["t"], run["refused"]))
    out = []
    for task, runs in by.items():
        refused = sum(1 for _t, r in runs if r)
        if refused:
            out.append((task, len(runs), refused, sorted(t for t, _r in runs)))
    return sorted(out, key=lambda item: (-item[2], item[0]))


def last_day(found: rd.Found, p: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """A profile and its jobs, holding at least the last 24 hours: as the page has them, or read again from
    then when the page's own days start later (`--days 1`)."""
    since = found.w["now"] - RECENT
    if p["problem"] is None and since < found.w["start_ts"]:
        if "last_day" not in p:
            again = rd.new_profile(p["name"], p["folder"], p["db"])
            rd.read_db(again, since, found.w["end_ts"])
            if again["problem"] is None:
                again["jobs"] = p["jobs"]
                rd.read_fires(again, since, found.w["end_ts"])
                if again["fires"] is None:
                    rd.read_replies(again)
            p["last_day"] = again
        if p["last_day"]["problem"] is None:
            return p["last_day"], rd.jobs_of(p["last_day"], found.w)
    return p, [j for j in found.jobs if j["profile"] is p]


def failed_on(
    p: dict[str, Any], j: dict[str, Any], w: dict[str, Any], calls: list[tuple[float, str]]
) -> bool:
    """Whether one of these refused `calls` (time, plan) was made while a run of the job that failed in the
    last 24 hours was going, on the plan the run was billed to. A run that does not say how long it took
    has no such time: a refusal hours before or after it is no sign. The run's plan: by the rows of the run's
    own sessions, or for a run with none by those of the job's other runs. A run whose rows (or, with
    none, whose job's rows) name several plans is a doubt and gives none."""
    runs = sorted(j["runs"], key=lambda f: f["t"])
    if not any(f["outcome"] == "failed" and in_last_day(w, f["t"]) for f in runs):
        return False
    billed: dict[str, set[str]] = collections.defaultdict(set)
    for r in p["rows"]:
        if p["job_of"].get(r["sid"]) == j["id"] and r["task"] in rd.CONVERSATION_TASKS and r["plan"].strip():
            billed[p["root_of"][r["sid"]]].add(r["plan"].strip())
    for f, roots in zip(runs, quiet.pair(runs, p["runs"].get(j["id"], {})), strict=True):
        if f["outcome"] != "failed" or not in_last_day(w, f["t"]):
            continue
        plans = set().union(*(billed.get(root, set()) for root in roots)) or set().union(*billed.values())
        during = quiet.fits(f)
        if len(plans) == 1 and during is not None:
            since, before = during
            if any(since <= t <= before and plan in plans for t, plan in calls):
                return True
    return False


def tied_jobs(found: rd.Found, p: dict[str, Any]) -> tuple[list[dict[str, Any]], list[str]]:
    """The live jobs of agent `p` that the record ties to a refusal of the last 24 hours by a plan that
    refuses it now, and whose each of those refused calls was (`rd.whose`). A job is tied when a refused
    call was made in one of its runs; or when a refused call that the log ties to no session on record was
    made during one of its runs that failed, on that run's plan (`failed_on`). That a job ran is no tie:
    pausing the wrong one stops useful work."""
    if p["problem"] is not None:
        return [], []
    plans = {plan for q, plan, _n, since in recent_refusals(found) if q is p and since < NOW}
    seen, jobs = last_day(found, p)
    calls = [
        (t, plan.strip(), *rd.whose(seen, tag))
        for t, plan, tag in p["refusals"]
        if plan in plans and in_last_day(found.w, t)
    ]
    owners = {job for _t, _plan, _kind, job in calls if job is not None}
    loose = [(t, plan) for t, plan, kind, _job in calls if kind in (rd.NO_TAG, rd.NOT_KNOWN)]
    tied = [
        j for j in jobs if j["status"] == "live" and (j["id"] in owners or failed_on(seen, j, found.w, loose))
    ]
    return tied, [kind for _t, _plan, kind, _job in calls]


def fired_jobs(
    found: rd.Found, p: dict[str, Any], tied: list[dict[str, Any]]
) -> tuple[list[tuple[dict[str, Any], int, int]], bool]:
    """The live jobs of a profile that fired in the last 24 hours: (job, fires, failed fires), most first;
    only the ones with failed fires when the per-fire file shows any and every tied job is one of them;
    and whether that is so. The `tied` jobs come first, also one whose run is not counted in these hours."""
    ids = {j["id"] for j in tied}
    fired = []
    for j in last_day(found, p)[1]:
        if j["status"] != "live":
            continue
        runs = [r for r in j["runs"] if in_last_day(found.w, r["t"])]
        if runs or j["id"] in ids:
            fired.append((j, len(runs), sum(1 for r in runs if r["outcome"] == "failed")))
    failing = [item for item in fired if item[2]]
    if failing and ids <= {j["id"] for j, _n, _bad in failing}:
        order = sorted(failing, key=lambda item: (-item[2], -item[1], item[0]["id"]))
    else:
        failing, order = [], sorted(fired, key=lambda item: (-item[1], item[0]["id"]))
    return sorted(order, key=lambda item: item[0]["id"] not in ids), bool(failing)


def shadow_hint(job: str) -> list[str]:
    """The lines under a cut that asks for a pre-check: the sentence, then the `wrap` command with the
    cut's job id, whole. Started by the entry point, both commands in their `uvx` form."""
    if started.by_entry_point():
        wrap = started.command("shadow", f"wrap --job {job} --check YOUR_CHECK.py")
        return [
            *wrapped(UVX_HINT, "     ", "     "),
            "       " + started.command("shadow", "starter --help"),
            *wrapped(UVX_WRAP, "     ", "     "),
            "       " + wrap,
        ]
    return [*wrapped(SHADOW_HINT, "     ", "     "), "       " + SHADOW_COMMAND.format(job=job)]


def shadow_now(home: str) -> list[str]:
    """The lines under a cut whose pre-check runs in shadow: where to see what it would skip. `home`: the
    home its command names, as a shell takes it."""
    if started.by_entry_point():
        report = started.command("shadow", f"report --log SHADOW_LOG --audit AUDIT_FILE --home {home}")
        return [*wrapped(UVX_NOW, "     ", "       "), "       " + report]
    return wrapped(SHADOW_NOW.format(home=home), "     ", "       ")


#: Under "Nothing to cut was found": the rule no job met (the numbers of `_cuts` and `where_quiet`).
NONE_MET = (
    f"A scheduled job is named for a pre-check when {GATE_MIN_RUNS} or more of its runs ended, at least "
    f"{GATE_SHARE:.0%} of them sent nothing, {quiet.QUIET_MIN} or more of those only read, and it still "
    f"costs {CUT_FLOOR:.0%} of the home's tokens or more. None met all of it."
)
#: Under "No cut is offered": a home without a cut has nothing to note for `saved`, so its week is two pages.
WEEK_LINE = "  To see what changes in a week: add --dir ~/agent-counter now, and again in seven days."


def ask_line(k: int) -> str:
    """The line under the cuts that says `--ask` exists, naming the numbers of the `k` cuts printed."""
    others = f" (or {', '.join(str(n) for n in range(2, k + 1))})" if k > 1 else ""
    return (
        f"  To hand a cut to your agent: add --ask 1{others} to this command; it prints a message to paste."
    )


def refused_with_ask(args: argparse.Namespace) -> str | None:
    """The first option given that `--ask` does not go with."""
    given = {
        "--json": args.json,
        "--all": args.all,
        "--dir": args.dir,
        "--reader claude-code": args.reader == "claude-code",
    }
    return next((option for option, value in given.items() if value), None)


def refused_with_share(args: argparse.Namespace) -> str | None:
    """The first option given that `--share` does not go with: it would do nothing or bring your words in."""
    given = {
        "--json": args.json,
        "--with-text": args.with_text,
        "--ask": args.ask is not None,
        "--all": args.all,
        "--dir": args.dir,
        "--reader claude-code": args.reader == "claude-code",
    }
    return next((option for option, value in given.items() if value), None)


def pause_command(p: dict[str, Any], job: str, with_text: bool) -> str | None:
    """The harness's command that pauses a job, or None when the page cannot print it: an id or a
    profile of another shape, a database given alone, or a profile name without `--with-text`."""
    if p["cli"] is None or not CRON_ID.fullmatch(job):
        return None
    if p["cli"] == "":
        return f"{PAUSE} {job}"
    if not with_text or not PROFILE_ID.fullmatch(p["cli"]):
        return None
    return f"hermes -p {p['cli']} cron pause {job}"


# --- Words on the page ---------------------------------------------------------------------------------


def short(x: float) -> str:
    """Tokens in millions with one decimal, or thousands under a million."""
    x = round(x)
    if x >= 999_500:
        return f"{x / 1e6:.1f}M"
    if x >= 1_000:
        return f"{round(x / 1000)}k"
    return "0" if x <= 0 else "<1k"


def pct(part: float, whole: float) -> str:
    if not whole:
        return "-"
    share = 100 * part / whole
    return f"{share:.0f}%" if share >= 1 or not part else "<1%"


def agent(p: dict[str, Any], with_text: bool) -> str:
    name = p["name"] if len(p["name"]) <= 24 else p["name"][:23] + "~"
    return f"agent {p['number']}" + (f" ({name})" if with_text else "")


def agents(ps: list[dict[str, Any]], with_text: bool) -> str:
    names = [agent(p, with_text) for p in sorted(ps, key=lambda p: p["number"])]
    if len(names) == 1:
        return names[0]
    if len(names) > 3:
        return f"{len(names)} agents"
    return "agents " + ", ".join(n.removeprefix("agent ") for n in names)


def job_label(j: dict[str, Any], with_text: bool) -> str:
    label = f"job {j['id'][:8]}"
    if with_text and j["name"]:
        label += f' "{j["name"]}"'
    return label


def upper(text: str) -> str:
    return text[:1].upper() + text[1:]


def lower(text: str) -> str:
    return text[:1].lower() + text[1:]


def found_job(found: rd.Found, j: dict[str, Any]) -> str:
    """A job in a sentence: "a job of agent 1 (id a1a1a1a1)"; its name and its agent's only with
    --with-text."""
    of = f" of {agent(j['profile'], found.args.with_text)}" if len(found.read) > 1 else ""
    if found.args.with_text and j["name"]:
        return f'job "{j["name"]}"{of} (id {j["id"][:8]})'
    return f"a job{of} (id {j['id'][:8]})"


def asking(found: rd.Found, ps: list[dict[str, Any]]) -> str:
    """Whom to ask: "Ask your agent" on a home of one agent; an agent refused in the last 24 hours is
    asked once its plan resets."""
    late = len(ps) == 1 and id(ps[0]) in refused_lately(found)
    if len(found.read) == 1:
        return "Once your agent's plan resets, ask it" if late else "Ask your agent"
    if len(ps) == 1:
        who = agent(ps[0], found.args.with_text)
        return f"Once {who}'s plan resets, ask it" if late else f"Ask {who}"
    return "Ask each of them"


def times(n: float) -> str:
    if 0.95 <= n < 1.5:
        return "once"
    return f"{n:.0f} times" if n >= 1.5 else f"{n:.1f} times"


def ago(seconds: float) -> str:
    minutes = max(round(seconds / 60), 1)
    if minutes < 60:
        return f"{minutes} minute{'s' * (minutes != 1)} ago"
    hours = round(minutes / 60)
    return f"{hours} hour{'s' * (hours != 1)} ago"


def wrapped(text: str, first: str = "", rest: str = "  ", width: int = WIDTH) -> list[str]:
    out, line = [], first
    for word in text.split(" "):
        if len(line) + len(word) + 1 > width and line.strip():
            out.append(line.rstrip())
            line = rest
        line += word + " "
    out.append(line.rstrip())
    return out


def table(head: list[str], body: list[list[str]], indent: str = "  ") -> list[str]:
    """Two spaces between the columns; when a line would pass WIDTH, one for as many as it takes, from the
    left."""
    widths = [max(len(row[i]) for row in [head, *body]) for i in range(len(head))]
    over = len(indent) + sum(widths) + 2 * (len(widths) - 1) - WIDTH
    out = []
    for row in [head, *body]:
        line = indent + row[0].ljust(widths[0])
        for i, cell in enumerate(row[1:], start=1):
            line += (" " if i <= over else "  ") + cell.rjust(widths[i])
        out.append(line.rstrip())
    return out


# --- The page ------------------------------------------------------------------------------------------


class Page:
    def __init__(self, profiles: list[dict[str, Any]], args: argparse.Namespace, w: dict[str, Any]):
        self.args, self.w = args, w
        self.found = rd.Found(profiles, args, w)
        self.no_ticks_yet = False
        # what a pre-check did in shadow decides on its job's cut (`shadow_refuses`), so it is read first
        self.found.ticks, self.unread_ticks = self.shadow_ticks()
        self.text = args.with_text
        self.named: set[int] = set()  # jobs named under the refusals: not named again as a cut
        self.cut_jobs: list[dict[str, Any]] = []  # the job of each cut, in the cuts' order
        self.previous: dict[str, Any] | str | None = None  # the record of the last page (--dir)
        self.cuts_shown = CUTS

    def lines(self) -> list[str]:
        w, f = self.w, self.found
        out = [
            f"Where the tokens went: {w['days']} days, {w['start']} to {w['end']} (the agents' own record)"
        ]
        out += self.refused()
        if w["end_ts"] <= time.time():  # the --to day is over: "now" on this page is its end
            out.append(
                f'(The last 24 hours and "ago" on this page are counted up to the end of {w["end"]}, '
                "the --to day.)"
            )
        if f.bad:
            out += wrapped(f"Not read: {agents(f.bad, self.text)}. The reasons are under --all.", "", "  ")
        if not f.total:
            day = self.latest_day()
            out += [
                "",
                "Nothing to count: no model call of the agents read falls in these days."
                + (f" Latest call {day}; try --to {day}." if day else ""),
                "(--sample prints a made-up agent's page.)",
            ]
            if self.args.runs and not self.args.all:
                out.append("The runs files given are shown with --all.")
            return out + (self.rest() if self.args.all else [])
        out += ["", *self.by_plan(), "", *self.cut_lines()]
        since = last.lines(self, short)
        out += [*([""] if since else []), *since, "", *self.words()]
        if self.args.all:
            out += self.rest()
        else:
            out.append(
                "The rest (every job, each agent, this add-on's share, what the page does not know): --all"
            )
            out.append("To tell us what your home looks like (numbers only, safe to paste): add --share")
        return out

    # 1
    def refused(self) -> list[str]:
        logged = [p for p in self.found.read + self.found.bad if p["refusals"] is not None]
        unknown = [p for p in self.found.read if p["refusals"] is None]
        recent = recent_refusals(self.found)
        refused = [item for item in recent if item[3] < NOW]
        if not logged:
            return ["Refused by a plan in the last 24 hours: not known (no agent has a log)."]
        out = []
        told: set[int] = set()
        for p, plan, n, since in refused[:SHOWN]:
            on = self.found.plan_label(rd.plan_name(plan)).removeprefix(
                "plan "
            )  # "plan 1", not "plan plan 1"
            out += wrapped(
                f"Refused now: {agent(p, self.text)} on plan {on}: {refused_calls(n)} in the last "
                f"24 hours, latest {ago(since)}.",
                "",
                "  ",
            )
            if id(p) not in told:
                told.add(id(p))
                out += self.firing(p)
        if len(refused) > SHOWN:
            out.append(f"  and {len(refused) - SHOWN} more refused now (--all)")
        if not refused and recent:
            p, _plan, n, since = recent[0]
            out += wrapped(
                f"No agent is refused by its plan now. In the last 24 hours: {agent(p, self.text)}, "
                f"{refused_calls(n)}, latest {ago(since)}.",
                "",
                "  ",
            )
        elif not refused:
            out.append("No agent was refused by its plan in the last 24 hours.")
        if unknown:
            # After the last "Refused now" block, at the left edge: not inside another agent's block.
            out += wrapped(f"(Not known for {agents(unknown, self.text)}: no log.)", "", "  ")
        return out

    def firing(self, p: dict[str, Any]) -> list[str]:
        """What keeps retrying against a refused agent's plan: its task-board tasks with refused starts
        and its live jobs that fired in the last 24 hours; whom to tell and the commands for them, for a
        job only when the record ties it to the refusal (`tied_jobs`)."""
        f = self.found
        tasks = board_starts(f, p)
        jobs: list[tuple[dict[str, Any], int, int]] = []
        failed = False
        tied, whose = tied_jobs(f, p)
        if whose and not tasks and not tied and set(whose) == {rd.OF_CHAT}:
            return wrapped(OTHER_WORK, "  ", "    ")
        if p["problem"] is None:
            jobs, failed = fired_jobs(f, p, tied)
            ids = {j["id"] for j, _n, _bad in jobs}
            self.named.update(id(j) for j in f.jobs if j["profile"] is p and j["id"] in ids)
        board: list[str] = []
        if tasks:
            k, starts = len(tasks), sum(item[1] for item in tasks)
            refused = sum(item[2] for item in tasks)
            gaps = [b - a for _t, _s, _r, ts in tasks for a, b in itertools.pairwise(ts)]
            minutes = max(round(statistics.median(gaps) / 60), 1) if gaps else None
            what = "1 task on the task board was" if k == 1 else f"{k} tasks on the task board were"
            text = f"{what} started {'once' if starts == 1 else f'{starts:,} times'} in the last 24 hours"
            if minutes is not None:
                text += f" (about every {minutes} minute{'s' * (minutes != 1)})"
            text += (
                "; every start was refused."
                if refused == starts
                else f"; {refused:,} of the starts were refused."
            )
            board = wrapped(text, "  ", "    ")
        said: list[str] = []
        if p["problem"] is not None:
            said = ["  Which of its jobs fired is not known: its database was not read."]
        elif jobs:
            shown = jobs[:FIRING]
            if failed:
                parts = [f"{job_label(j, self.text)} ({bad:,} of {n:,} runs failed)" for j, n, bad in shown]
                head = "Scheduled jobs that failed in the last 24 hours:"
            else:
                parts = [
                    f"{job_label(j, self.text)} "
                    f"({f'{n:,} run' + 's' * (n != 1) if n else 'no run counted in these hours'})"
                    for j, n, _bad in shown
                ]
                head = "Scheduled jobs that ran in the last 24 hours:"
            more = f" and {len(jobs) - FIRING} more" if len(jobs) > FIRING else ""
            said = wrapped(f"{head} {', '.join(parts)}{more}.", "  ", "    ")
        failed_runs = sum(bad for _j, _n, bad in jobs)
        out = [*said, *board] if failed and failed_runs > sum(item[2] for item in tasks) else [*board, *said]
        unnamed = whose.count(rd.NO_TAG) if not tasks and not tied else 0
        if unnamed:
            calls = "" if unnamed == len(whose) else f" for {unnamed:,} of the {len(whose):,} refused calls"
            out = [*wrapped(NO_SESSION.format(calls=calls), "  ", "    "), *out]
        if not tasks and not jobs:
            if p["problem"] is None:
                board_read = bool(self.w.get("board") and self.w["board"]["files"])
                out.append(
                    "  No task on the task board and no scheduled job of this agent started in the last "
                    "24 hours."
                    if board_read
                    else "  None of its live scheduled jobs ran in the last 24 hours."
                )
            return out
        tied_ids = {j["id"] for j in tied}
        stoppable = [item for item in jobs if item[0]["id"] in tied_ids]
        if tasks or stoppable:
            out += self.remedy(p, tasks, stoppable, every=len(stoppable) == len(jobs))
        left = len(jobs) - len(stoppable)
        if left and not unnamed:  # the line above them says it already
            which = "this job" if len(jobs) == 1 else "these jobs" if left == len(jobs) else "the other jobs"
            them = "it" if len(jobs) == 1 else "them"
            out += wrapped(NO_PAUSE.format(which=which, them=them), "  ", "    ")
        printable = [t for t, *_rest in tasks if TASK_ID.fullmatch(t) or (self.text and CRON_ID.fullmatch(t))]
        # every command, never a part of the list: a job left out keeps knocking
        commands = [f"{BLOCK} {t}" for t in printable]
        paused = [c for j, _n, _bad in stoppable if (c := pause_command(p, j["id"], self.text))]
        commands += paused
        if commands:
            # no full stop after a command: it would be copied with it
            # each command whole on its own line: a wrapped one cannot be pasted
            out += ["  For that person:", *(f"    {c}" for c in commands)]
            undo = [f"{UNBLOCK} {' '.join(printable)}"] if printable else []
            undo += [c.replace(" cron pause ", " cron resume ") for c in paused]
            # blocked and paused things stay so: nothing restarts them when the plan answers again
            out += wrapped(
                "To undo once the plan answers again (a weekly limit can take days; until then these "
                "stay stopped, and nothing restarts them by itself):",
                "  ",
                "    ",
            )
            out += [f"    {c}" for c in undo]
        return out

    def remedy(
        self,
        p: dict[str, Any],
        tasks: list[tuple[str, int, int, list[float]]],
        jobs: list[tuple[dict, int, int]],
        every: bool,
    ) -> list[str]:
        """One sentence for whoever runs the machine (an agent refused now cannot act on it). `every`: the
        jobs are all those named above it; else it says which of them."""
        f = self.found
        acts = []
        if tasks:
            acts.append("block this task" if len(tasks) == 1 else f"block these {len(tasks)} tasks")
        if jobs and not every:
            ids = [job_label(j, self.text) for j, _n, _bad in jobs[:FIRING]]
            more = f" and {len(jobs) - FIRING} more" if len(jobs) > FIRING else ""
            acts.append(f"pause {', '.join(ids)}{more}")
        elif jobs:
            acts.append("pause this job" if len(jobs) == 1 else f"pause these {len(jobs)} jobs")
        text = f"Tell whoever runs this machine: {' and '.join(acts)} until the plan resets."
        if len(f.read) > 1:
            late = refused_lately(f)
            calm = [q["number"] for q in f.read if q["refusals"] is not None and id(q) not in late]
            if calm:
                text += f" Or ask agent {min(calm)} to do it."
        missing = [j for j, _n, _bad in jobs[:FIRING] if pause_command(p, j["id"], self.text) is None]
        if missing:
            these = "the job" if len(missing) == 1 else "these jobs"
            named = not self.text and all(pause_command(p, j["id"], True) for j in missing)
            if named:
                text += (
                    f" (The command to pause {these} names {agent(p, False)}'s profile: run this page with "
                    "--with-text to see it.)"
                )
            else:
                text += f" (The page cannot write the command to pause {these}.)"
        return wrapped(text, "  ", "    ")

    # 2
    def by_plan(self) -> list[str]:
        f = self.found
        since, until, days = recent(self.w)
        late: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
        for p in f.read:
            for r in p["rows"]:
                if since <= r["t"] < until:
                    late[rd.plan_name(r["plan"])][rd.column(p, r)] += rd.tokens(r)
        empty: collections.Counter = collections.Counter()
        names = sorted(
            set(f.plans) | set(late),
            key=lambda n: (-sum(late.get(n, empty).values()), -sum(f.plans.get(n, empty).values()), n),
        )
        plans = [(f.plan_label(n), late.get(n, empty), f.plans.get(n, empty)) for n in names]
        if len(plans) > MAX_PLANS:
            last: collections.Counter = collections.Counter()
            every: collections.Counter = collections.Counter()
            for _name, counts, whole in plans[MAX_PLANS - 1 :]:
                last.update(counts)
                every.update(whole)
            plans = [*plans[: MAX_PLANS - 1], (f"{len(plans) - MAX_PLANS + 1} other plans", last, every)]
        total_late = sum(sum(c.values()) for _n, c, _w in plans)
        total = (
            "total",
            sum((c for _n, c, _w in plans), collections.Counter()),
            sum((w for _n, _c, w in plans), collections.Counter()),
        )
        rows = [*plans, total]
        body = []
        for name, counts, whole in rows:
            spent = sum(counts.values())
            body.append(
                [
                    rd.cut(name),
                    short(spent / days) if days > 0 else "0",
                    pct(spent, total_late) if spent else "-",
                    *(short(counts[c] / days) if days > 0 else "0" for c in rd.COLUMNS),
                    short(sum(whole.values())),
                ]
            )
        out = [
            f"Tokens a day by plan over the {lately(self.w)}, and who asked for them (M = million, "
            "k = thousand):"
        ]
        if day := self.latest_day():
            out.append(f"  No model call in the {lately(self.w)}: latest call {day}; try --to {day}.")
        else:
            out += table(
                ["plan", "a day", "share", *(HEADS[c] for c in rd.COLUMNS), f"all {self.w['days']} days"],
                body,
            )
            older, sessions = rd.may_be_older(f.read, since, until)
            if older and older >= OLDER_SHARE * total_late:
                out += wrapped(
                    f"Up to {rd.at_most(older, total_late)} of these tokens may be older than the "
                    f"{lately(self.w)}: {sessions:,} session{'s' * (sessions != 1)} began before that, or "
                    "with no start recorded, and the agent's record keeps one total for a session, dated by "
                    "its last call.",
                    "  ",
                    "  ",
                )
        if n := linked_profiles(f):
            # The harness runs such a profile as one of the home's, so leaving it out would hide its tokens.
            out.append(
                f"  {n} of its profiles {'is' if n == 1 else 'are'} a link to a folder outside this home; "
                f"counted, as the agent runs {'it' if n == 1 else 'them'}."
            )
        if f.plan_label.aliased:
            out.append("  Plan 1, 2, ...: a recorded name that could be private; --with-text prints it.")
        out += wrapped(
            "Handed on: work one agent handed to another (the task board, helpers). On its own: work an "
            "agent "
            "started by itself (reviews, titles, summaries, this add-on's check).",
            "  ",
            "  ",
        )
        return out

    # 3
    def cut_lines(self) -> list[str]:
        self.cut_jobs.clear()
        spoke: list[dict[str, Any]] = []
        acted: list[dict[str, Any]] = []
        got = _cuts(self.found, frozenset(self.named), spoke, acted)
        self.cut_jobs.extend(item["job"] for item, _text in got)
        found = [(item["saves_a_day"], text) for item, text in got]
        shares = [item["share_of_cost"] for item, _text in got[:CUTS]]
        known = any(part is not None for part in shares)
        # A trade is printed last whatever its share, so the order is that of the savings.
        savings = sum(item["saves_a_day"] is not None for item, _text in got[:CUTS])
        order = "; the largest share of cost first" if known and savings > 1 else ""
        if order and savings < len(shares):
            order = "; largest share of cost first, a trade last"
        out = [f"What could be cut (tokens a day{order}):"]
        if not found:
            day = self.latest_day()
            out.append(
                f"  Nothing to cut: latest call {day}; try --to {day}."
                if day
                else "  No cut is offered. Looked at:"
                if acted
                else f"  Nothing to cut was found in the {lately(self.w)}."
            )
            if not (day or acted or spoke or self.named or self.args.all):
                out += wrapped(NONE_MET, "  ", "    ")
            if not (day or self.args.dir or self.args.all or self.args.to) and homes_of(self.args):
                out.append(WEEK_LINE)
        from . import where_ask  # here, not at the top: it imports this module

        hinted = False
        for number, ((save, text), j) in enumerate(zip(found[:CUTS], self.cut_jobs, strict=False), start=1):
            out += wrapped(f"{number}. {text}", "  ", "     ")
            if save is None:
                continue  # a trade: no pre-check is suggested or held
            if j["shadow"]:
                out += shadow_now(where_ask.quoted(where_ask.home_given(self, j["profile"])))
            elif not j["gate"] and not hinted and CRON_ID.fullmatch(j["id"]):
                hinted = True
                out += shadow_hint(j["id"])
            out += self.shadow_lines(j)
        for item in spoke[:SPOKE]:
            out += wrapped(spoke_said(self.found, item), "  ", "    ")
        shown = acted if self.args.all else acted[:SPOKE]
        for item in shown:
            out += wrapped(item["text"], "  ", "    ")
        if len(acted) > len(shown):
            out.append(f"  And {len(acted) - len(shown):,} more not offered (--all says why).")
        k = len(unsaid(self.found))
        if k and not self.args.all:
            out += wrapped(
                f"For {k:,} job{'s' * (k != 1)} the agent's own record does not say whether its runs were "
                "silent, so the page cannot tell whether they could be cut (--all says which).",
                "  ",
                "    ",
            )
        if self.unread_ticks:
            out.append("  The shadow log could not be read.")
        elif self.no_ticks_yet:
            out.append("  No tick in shadow yet: the shadow log is not there.")
        if (found or spoke or acted) and len(self.found.read) > 1 and not self.text:
            # every job named here on a home of several agents names its agent by number (`found_job`)
            out.append("  Agent 1, 2, ...: the profiles of this home; --with-text prints their names.")
        # Not under --all, which --ask does not go with, nor for a database given alone (no home to name).
        if found and not self.args.all and (self.args.home or not self.args.state_db):
            out.append(ask_line(min(len(found), CUTS)))
        if known:
            # once, under the cuts that state a share; the ratios of the models of the days they are from
            pre_check = any(item["replay"] is not None for item, _text in got[:CUTS])
            out += wrapped(note(self.cut_models(pre_check)), "  ", "  ")
        return out

    def cut_models(self, pre_check: bool) -> set[str]:
        """The models of the rows the cuts' shares are of (the last CUT_DAYS days; with a pre-check cut
        the replay's days), for the note."""
        since, until, _days = recent(self.w)
        if pre_check:
            since = max(self.w["start_ts"], until - quiet.REPLAY_DAYS * 86400)
        return {r.get("model") for p in self.found.read for r in p["rows"] if since <= r["t"] < until}

    def shadow_ticks(self) -> tuple[list[dict[str, Any]] | None, bool]:
        """With --shadow-log: its ticks in the window (None without it), and whether it did not read."""
        given = getattr(self.args, "shadow_log", None)
        if not given:
            return None, False
        self.no_ticks_yet = not Path(given).expanduser().exists()  # the wrapper makes it at its first tick
        if self.no_ticks_yet:
            return None, False
        try:
            ticks, _skipped = shadow.read_log(Path(given).expanduser())
        except (OSError, UnicodeDecodeError):
            return None, True
        return [t for t in ticks if self.w["start_ts"] <= t["t"] < self.w["end_ts"]], False

    def shadow_lines(self, j: dict[str, Any]) -> list[str]:
        """Under a cut: what the job's pre-check in shadow would have skipped, by the fixed rule."""
        t = shadow_tally(self.found, j)
        if t is None:
            return []
        if isinstance(t, str):
            return wrapped(f"In shadow: not compared ({t}).", "     ", "       ")
        return wrapped(f"In shadow ({t['ticks']:,} ticks): {shadow.verdict(t)}", "     ", "       ")

    @property
    def recent(self) -> tuple[float, float, float]:
        return recent(self.w)

    def daily_said(self) -> str:
        """The rule of `daily` in the page's words, with the days this page has."""
        n = min(DAILY_DAYS, calendar_days(self.w))
        return f"at least {n} of the {lately(self.w)}" if self.w["days"] > 1 else "the last day"

    def latest_day(self) -> date | None:
        """When no model call of the agents read falls in the last CUT_DAYS days: the day of the latest
        call before the page's end, any day, so the page can say which --to shows one. None when a call
        falls in those days, when no call is known, and with --all or --json (those stay as they are)."""
        if self.args.all or getattr(self.args, "json", False):
            return None
        since, until, _days = recent(self.w)
        if any(since <= r["t"] < until for p in self.found.read for r in p["rows"]):
            return None
        times = [p["latest"] for p in self.found.read if p.get("latest") is not None]
        return rd.local_day(max(times)) if times else None

    # 4
    def words(self) -> list[str]:
        return [
            "Tokens: the pieces of text a model reads and writes; a plan counts them against its limits.",
            "Plan: the provider account an agent's calls are billed to, as the agent records it.",
            'Sent nothing: a run that ended with the "nothing to report" mark. Only read: no other tool '
            "call.",
            "Refused call: a call a plan turned away (HTTP 429); the retries of one call count once.",
        ]

    # --- --json -------------------------------------------------------------------------------------

    def data(self) -> dict[str, Any]:
        """The page's numbers as one object (schema satis.where/1), from the same data the page is
        rendered from. `name` keys only with --with-text and only where the page would print one."""
        self.lines()  # fills `self.named`, as the page does
        quiet.attach(self.found)
        f, w, text = self.found, self.w, self.text

        def named(out: dict[str, Any], j: dict[str, Any]) -> dict[str, Any]:
            if text and j["name"]:
                out["name"] = j["name"]
            return out

        by_kind = []
        for name in sorted(f.plans, key=lambda n: (-sum(f.plans[n].values()), n)):
            counts = f.plans[name]
            by_kind.append(
                {"plan": f.plan_label(name)}
                | {c_name: round(counts[c]) for c_name, c in zip(KIND_KEYS, rd.COLUMNS, strict=True)}
                | {"total": round(sum(counts.values()))}
            )
        agents_out = []
        for p in sorted(f.read + f.bad, key=lambda p: p["number"]):
            row: dict[str, Any] = {
                "agent": p["number"],
                "read": p["problem"] is None,
                "problem": p["problem"],
                "tokens": round(p["tokens"]),
                "before": round(p["before"]),
                "fallback": round(p["fallback"]),
                "fire_file": p["fires"] is not None,
                "fire_lines_without_outcome": p["fires_unsaid"],
                "jobs_file": p["jobs"] is not None,
                "refused_24h": None
                if p["refusals"] is None
                else sum(1 for t, _plan, _tag in p["refusals"] if in_last_day(w, t)),
                "refused_in_log": None if p["refusals"] is None else len(p["refusals"]),
            }
            if text:
                row["name"] = p["name"]
            agents_out.append(row)
        order = {"live": 0, "paused": 1, "finished": 2, "one-off": 3}
        jobs_out = []
        for j in sorted(f.jobs, key=lambda j: (order.get(j["status"], 4), -j["tokens"], j["id"])):
            o = j["outcomes"]
            did = collections.Counter(run["did"] for run in j["runs"])
            jobs_out.append(
                named(
                    {
                        "job": j["id"][:8],
                        "agent": j["profile"]["number"],
                        "status": j["status"],
                        "pre_check": bool(j["gate"]),
                        "runs": j["count"],
                        "said_nothing": o["said nothing"],
                        "said_something": o["said something"],
                        "failed": o["failed"],
                        "no_reply_stored": o["no reply stored"],
                        "tokens": round(j["tokens"]),
                        "silent_tokens": round(j["silent_tokens"]),
                        "only_read": did[quiet.QUIET],
                        "acted": did[quiet.ACTED],
                        "unseen": did[quiet.UNSEEN],
                        "days": j["days"],
                    },
                    j,
                )
            )
        refused_out = []
        for p, plan, n, since in recent_refusals(f):
            now_refused = since < NOW
            only_failed, jobs = False, []
            if now_refused and p["problem"] is None:
                fired, only_failed = fired_jobs(f, p, tied_jobs(f, p)[0])
                jobs = [named({"job": j["id"][:8], "runs": runs, "failed": bad}, j) for j, runs, bad in fired]
            refused_out.append(
                {
                    "agent": p["number"],
                    "plan": f.plan_label(rd.plan_name(plan)),
                    "calls_24h": n,
                    "last_seconds_ago": round(since),
                    "refused_now": now_refused,
                    "only_failed": only_failed if now_refused else False,
                    "jobs": jobs,
                }
            )
        cuts_out = []
        spoke: list[dict[str, Any]] = []
        acted: list[dict[str, Any]] = []
        items = [item for item, _text in _cuts(f, frozenset(self.named), spoke, acted)]
        for rank, item in enumerate(items[:CUTS], start=1):
            j = item["job"]
            cut = {"rank": rank, "kind": item["kind"], "job": j["id"][:8], "agent": j["profile"]["number"]}
            # A cut the page words "a run" has no figure a day here either, and no share of a day: its
            # number is in `saves_a_run` or `takes_a_run`, the one the page prints.
            a_run, saving = item["a_run"], item["saves_a_day"] is not None
            for key in ("saves_a_day", "takes_a_day", "saves_weighted_a_day", "takes_weighted_a_day"):
                cut[key] = None if item[key] is None or a_run is not None else round(item[key])
            part = None if a_run is not None else item["share_of_cost"]
            cut["share_of_cost"] = None if part is None else round(part, 4)
            cut["saves_a_run"] = round(a_run) if a_run is not None and saving else None
            cut["takes_a_run"] = round(a_run) if a_run is not None and not saving else None
            cut |= {k: item[k] for k in CUT_COUNTS} | {"names_dates": item["names_dates"]}
            cut["model_from"] = item["model_from"]
            cut |= {k: quiet.as_json(item[k]) for k in ("replay", "replay_long")}
            rate = item["rate"] if a_run is None else None
            cut["a_day_from"] = None if rate is None else rate["a_day_from"]
            for key in ("replay_a_day", "recent_a_day"):
                cut[key] = None if rate is None else round(rate[key])
            if text:
                cut["latest_date"] = j["latest_date"].isoformat() if j["latest_date"] else None
            cuts_out.append(named(cut, j))
        spoke_out = [
            {"job": item["job"]["id"][:8], "agent": item["job"]["profile"]["number"]}
            | {k: item[k] for k in ("quiet", "told", "recent_quiet", "recent_told")}
            for item in spoke
        ]
        not_offered = [
            {"job": item["job"]["id"][:8], "agent": item["job"]["profile"]["number"]}
            | {"reason": item["reason"], "replay": quiet.as_json(item["replay"])}
            for item in acted
        ]
        silent_run_tools, without_calls = quiet.silent_tools(f.read)
        return {
            "schema": SCHEMA,
            "from": w["start"].isoformat(),
            "to": w["end"].isoformat(),
            "days": w["days"],
            "totals": {
                "tokens": round(f.total),
                "cache_read": round(f.cached),
                "may_be_older": rd.may_be_older(f.read, w["start_ts"], w["end_ts"])[0],
                f"may_be_older_{CUT_DAYS}_days": rd.may_be_older(f.read, *recent(w)[:2])[0],
                "agents_read": len(f.read),
                "agents_not_read": len(f.bad),
                "linked_profiles": linked_profiles(f),
            },
            "by_kind": by_kind,
            "agents": agents_out,
            "jobs": jobs_out,
            "refused": refused_out,
            "cuts": cuts_out,
            "spoke_lately": spoke_out,
            "not_offered": not_offered,
            "silent_run_tools": silent_run_tools,
            "silent_runs_without_calls": without_calls,
        }

    # --- --all -------------------------------------------------------------------------------------

    def rest(self) -> list[str]:
        out: list[str] = []
        for part in (
            self.all_agents,
            self.all_board,
            self.all_columns,
            self.all_jobs,
            self.all_reviews,
            self.all_since,
            self.all_first_calls,
            self.all_own_share,
            self.all_runs_files,
            self.all_words,
            self.all_unknowns,
        ):
            got = part()
            if got:
                out += ["", *got]
        return out

    def all_agents(self) -> list[str]:
        f, w = self.found, self.w
        out = [f"Each agent, {w['start']} to {w['end']} (the same days for each, from its database):"]
        for p in f.read:
            out += wrapped(
                f"{agent(p, self.text)}: {short(p['tokens'])} tokens; {short(p['before'])} of them in rows "
                f"that began before {w['start']} (a row counts on the day of its last call).",
                "  ",
                "    ",
            )
            if p["fallback"]:
                out.append(
                    f"    {p['fallback']:,} sessions had no per-call rows: read from their own totals."
                )
            if p["refusals"] is None:
                out.append("    no log: refusals not known")
            else:
                recent = sum(1 for t, _plan, _tag in p["refusals"] if in_last_day(w, t))
                out.append(
                    f"    refused calls in the log: {recent:,} in the last 24 hours, "
                    f"{len(p['refusals']):,} in all the log holds"
                )
            if p["fires"] is None:
                out.append("    no per-fire file: a run's outcome is its last stored reply")
            else:
                since = p.get("fires_from")
                out.append(
                    f"    per-fire file: from {rd.local_day(since).isoformat()}"
                    if since
                    else "    per-fire file: holds no fire"
                )
            if p["fires_unsaid"]:
                out += wrapped(
                    f"{p['fires_unsaid']:,} of its lines do not say whether the run was silent (an older "
                    "release of the harness?): those runs are counted as no reply stored",
                    "    ",
                    "      ",
                )
            jobs = p["jobs"]
            held = f"{len(jobs):,} job{'s' * (len(jobs) != 1)}" if jobs is not None else "not read"
            out.append("    jobs file: " + held)
            for what, n in sorted(p["skipped"].items()):
                out.append(f"    did not read: {n:,} {what}")
        for p in f.bad:
            out.append(f"  {agent(p, self.text)}: not read: {p['problem']}")
        if self.w["twice"]:
            twice = self.w["twice"]
            out.append(f"  {twice:,} database{'s' * (twice != 1)} reached twice: read once.")
        board = self.w.get("board")
        if board is not None:
            if board["files"]:
                n, runs = board["files"], [r for r in board["runs"] if r["t"] >= w["start_ts"]]
                line = (
                    f"  task board: read ({n} file{'s' * (n != 1)}); {len(runs):,} starts in these days, "
                    f"{sum(1 for r in runs if r['refused']):,} of them refused"
                )
                if board["skipped"]:
                    line += f"; {board['skipped']:,} rows did not read"
                out.append(line)
            for owner, reason in board["problems"]:
                where = "task board" if owner is None else f"task board in {agent(owner, self.text)}'s folder"
                out.append(f"  {where}: not read: {reason}")
            if board["named"]:
                n = board["named"]
                out.append(
                    f"  {n} named board{'s' * (n != 1)} (kanban/boards/) "
                    f"{'are' if n != 1 else 'is'} not read."
                )
        return out

    def all_board(self) -> list[str]:
        board, f = self.w.get("board"), self.found
        if not board or not board["files"]:
            return []
        late = [r for r in board["runs"] if in_last_day(self.w, r["t"]) and r["refused"]]
        out = ["Task board, the last 24 hours (tasks with a refused start):"]
        who = {id(r["agent"]): r["agent"] for r in late if r["agent"] is not None}
        for p in sorted(who.values(), key=lambda p: p["number"]):
            tasks = board_starts(f, p)
            starts, refused = sum(item[1] for item in tasks), sum(item[2] for item in tasks)
            shown = [
                f"{t} ({n:,} start{'s' * (n != 1)})"
                for t, n, _r, _ts in tasks
                if TASK_ID.fullmatch(t) or (self.text and CRON_ID.fullmatch(t))
            ]
            k = len(tasks)
            text = f"{agent(p, self.text)}: {k} task{'s' * (k != 1)}, {starts:,} starts, {refused:,} refused"
            if shown:
                text += ": " + ", ".join(shown)
            if k > len(shown):
                text += f"{',' if shown else ':'} and {k - len(shown)} whose ids are printed only "
                text += "with --with-text"
            out += wrapped(text, "  ", "    ")
        nobody = sum(1 for r in late if r["agent"] is None)
        if nobody:
            out.append(
                f"  {nobody:,} refused start{'s' * (nobody != 1)} of a profile that is not an agent "
                "read here."
            )
        if len(out) == 1:
            out.append("  No task had a refused start.")
        return out

    def all_columns(self) -> list[str]:
        f = self.found
        if not f.total:
            return []
        body = []
        sources: dict[str, int] = collections.Counter()
        tasks: dict[str, int] = collections.Counter()
        for p in f.read:
            counts: collections.Counter = collections.Counter()
            for r in p["rows"]:
                counts[rd.column(p, r)] += rd.tokens(r)
                if r["task"] in rd.CONVERSATION_TASKS:
                    source = f.source_label(rd.source_name(p, r))
                    sources[f"{HEADS[rd.column(p, r)]}: {source}"] += rd.tokens(r)
                else:
                    tasks[f.task_label(r["task"].strip())] += rd.tokens(r)
            whole = sum(counts.values())
            body.append([agent(p, self.text), *(short(counts[c]) for c in rd.COLUMNS), short(whole)])
            body[-1].append(pct(whole, f.total))
        out = ["By agent:", *table(["", *(HEADS[c] for c in rd.COLUMNS), "total", "share"], body)]
        out.append(f"  {pct(f.cached, f.total)} of all tokens were read from the cache.")
        out += cache_cost_line(f.cached, f.total, f.weighted, f.cached_weighted)
        out.append("By the source the agent records for a session (background calls apart):")
        for name, t in sorted(sources.items(), key=lambda item: (-item[1], item[0])):
            out.append(f"  {name}: {short(t)}")
        if tasks:
            out.append("On its own, by task (each counted once, in the on its own column):")
            for name, t in sorted(tasks.items(), key=lambda item: (-item[1], item[0])):
                out.append(f"  {name}: {short(t)}")
        if f.source_label.aliased or f.task_label.aliased:
            out.append(
                "  Source 1, task 1, ...: recorded names that could be private; --with-text prints them."
            )
        return out

    def all_jobs(self) -> list[str]:
        order = {"live": 0, "paused": 1, "finished": 2, "one-off": 3}
        jobs = sorted(self.found.jobs, key=lambda j: (order.get(j["status"], 4), -j["tokens"], j["id"]))
        if not jobs:
            return ["Scheduled jobs: none ran in these days."]
        quiet.attach(self.found)
        states = {"not in the jobs file": "not listed", "jobs file not read": "not read"}
        body = []
        for j in jobs:
            o = j["outcomes"]
            live = j["status"] == "live" and j["days"] and daily(j, self.w)
            body.append(
                [
                    job_label(j, False),
                    f"{j['profile']['number']}",
                    states.get(j["status"], j["status"]),
                    f"{j['count']:,}",
                    f"{o['said nothing']:,}",
                    f"{sum(r['did'] == quiet.QUIET for r in j['runs']):,}" if o["said nothing"] else "",
                    f"{o['failed']:,}",
                    short(j["tokens"]),
                    short(j["tokens"] / j["count"]) if j["count"] else "-",
                    short(j["tokens"] / j["days"]) if live else "",
                    "shadow" if j["shadow"] else "yes" if j["gate"] else "",
                ]
            )
        head = ["job", "agent", "state", "runs", "sent nothing", "only read", "failed", "tokens", "a run"]
        out = ["Every scheduled job that ran in these days (live first):"]
        out += table([*head, "a day", "pre-check"], body)
        if said := quiet.silent_tools_said(*quiet.silent_tools(self.found.read)):
            out += wrapped(said, "  ", "    ")
        no_reply = sum(j["outcomes"]["no reply stored"] for j in jobs)
        if no_reply:
            out += wrapped(
                "No reply stored (no per-fire file, no stored reply, or a per-fire line that does not say): "
                f"{no_reply:,} run{'s' * (no_reply != 1)}.",
                "  ",
                "    ",
            )
        if which := unsaid(self.found):
            # the page without --all counts these jobs and sends the reader here
            parts = [
                f"{job_label(j, False)} of agent {j['profile']['number']} "
                f"({j['outcomes']['no reply stored']:,} of {len(j['runs']):,})"
                for j in which
            ]
            out += wrapped(
                f"Live jobs whose per-fire lines do not say it for most runs: {', '.join(parts)}.",
                "  ",
                "    ",
            )
        out += wrapped(
            "Runs: the runs that reached the model (the harness writes no line for a tick its pre-check "
            "skipped). Failed: the harness recorded an error; never counted as sent nothing. Not listed: "
            "the job is no longer in the jobs file. A day: over the days from the job's first run in these "
            f"days to their end, for live jobs that ran on {self.daily_said()} only.",
            "  ",
            "  ",
        )
        named = [j for j in jobs if j["name"]]
        if self.text and named:
            out.append("  Names:")
            out += [f"  {job_label(j, True)}" for j in named]
        return out

    def all_reviews(self) -> list[str]:
        f = self.found
        since, until, days = recent(self.w)
        rows = [(p, r) for p in f.read for r in p["rows"] if r["task"] == rd.REVIEW_TASK]
        if not rows:
            return ["Background reviews: none in these days."]
        whole = sum(rd.tokens(r) for _p, r in rows)
        late = sum(rd.tokens(r) for _p, r in rows if since <= r["t"] < until)
        on = list({id(p): p for p, _r in rows}.values())
        who = f" on {agents(on, self.text)}" if len(f.read) > 1 else ""
        return wrapped(
            f"Background reviews{who} (after a chat the agent rereads it to save memories and skills): "
            f"{short(whole)} tokens in these days, {short(late / days) if days > 0 else '-'} a day in the "
            f"{lately(self.w)}. The setting {REVIEW_SETTING} in the agent's config.yaml turns them "
            "off: a trade, not a cut. Off: automatic memory and skill saving after a chat stops (/refine "
            "still runs a review when you ask).",
            "",
            "  ",
        )

    def all_since(self) -> list[str]:
        day = self.args.since
        if not day:
            return []
        cut = rd.day_start(date.fromisoformat(day))
        sides = (
            (self.w["start_ts"], cut, date.fromisoformat(day) - timedelta(days=1)),
            (cut, self.w["end_ts"], self.w["end"]),
        )
        out = [f"Scheduled jobs before {day} and from {day} on (runs; said something; tokens a day):"]
        body = []
        for j in self.found.jobs:
            row = [job_label(j, False), f"{j['profile']['number']}"]
            p = j["profile"]
            for since, until, last_day in sides:
                runs = [r for r in j["runs"] if since <= r["t"] < until]
                spent = sum(
                    rd.tokens(r)
                    for r in p["rows"]
                    if p["job_of"].get(r["sid"]) == j["id"] and since <= r["t"] < until
                )
                first = min((r["t"] for r in runs), default=None)
                days = (last_day - rd.local_day(first)).days + 1 if first is not None else 0
                said = sum(1 for r in runs if r["outcome"] == "said something")
                row += [f"{len(runs):,}", f"{said:,}", short(spent / days) if days > 0 else "-"]
            body.append(row)
        head = ["job", "agent", "runs before", "said", "a day", "runs from", "said", "a day"]
        out += table(head, body)
        out += wrapped(
            "A count, not a proof that nothing worth saying was skipped: a tick a pre-check skipped "
            "sent nothing, and the page cannot tell whether it should have.",
            "  ",
            "  ",
        )
        return out

    def all_first_calls(self) -> list[str]:
        out = ["What a session sends on its first call (from the log, while it still holds the start):"]
        start, end = self.w["start"].isoformat(), self.w["end"].isoformat()
        for p in self.found.read:
            if not p["logs"]:
                out.append(f"  {agent(p, self.text)}: no log")
                continue
            try:
                calls, _reviews, _n = cost.parse_log(p["logs"])
            except (OSError, ValueError) as error:
                out.append(f"  {agent(p, self.text)}: the log cannot be read ({type(error).__name__})")
                continue
            firsts = [c for c in calls if c["n"] == 1 and start <= c["day"] <= end]
            spent: dict[str, int] = collections.Counter()
            for r in p["rows"]:
                if r["task"] in rd.CONVERSATION_TASKS and r["model"]:
                    spent[r["model"]] += rd.tokens(r)
            main = max(spent.items(), key=lambda item: item[1])[0] if spent else None
            if main is None and firsts:
                main = collections.Counter(c["model"] for c in firsts).most_common(1)[0][0]
            mine = [c["prompt"] for c in firsts if c["model"] == main]
            cron = [
                c for c in firsts if p["sessions"].get(c["sid"], {}).get("source") == "cron" and c["prompt"]
            ]
            cold = sum(1 for c in cron if c["cr"] / c["prompt"] < COLD_BELOW)
            if not mine:
                out.append(f"  {agent(p, self.text)}: no first call in the log for these days")
                continue
            out += wrapped(
                f"{agent(p, self.text)}: the median first call on its main model sends "
                f"{short(statistics.median(mine))} tokens ({len(mine):,} sessions); {cold:,} of "
                f"{len(cron):,} scheduled runs began with under {COLD_BELOW:.0%} of it from the cache.",
                "  ",
                "    ",
            )
        out += wrapped(
            "A cold start moves tokens from the cache column to the other: it is not a cut. The log "
            "rotates, so a day it holds only in part counts only that part.",
            "  ",
            "  ",
        )
        return out

    def all_own_share(self) -> list[str]:
        f = self.found
        out = ["This add-on's own share:"]
        check = [r for p in f.read for r in p["rows"] if r["task"] == rd.CHECK_TASK]
        if check:
            t = sum(rd.tokens(r) for r in check)
            calls = sum(r["calls"] for r in check)
            out.append(
                f"  the check before a tool call: {calls:,} calls, {short(t)} tokens ({pct(t, f.total)}; "
                "counted once, in background)"
            )
        else:
            out.append("  the check before a tool call: no calls in these days")
        for p in f.read:
            marks = rd.placed(p["folder"] / rd.STARTS)
            if marks is None:
                continue  # no start log: `place` is off on this agent
            calls: dict[str, int] = collections.Counter()
            for r in p["rows"]:
                if r["task"] in rd.CONVERSATION_TASKS:
                    calls[cost._key(r["sid"])] += r["calls"]
            hit = [(size, calls[mark]) for mark, size in marks.items() if calls.get(mark)]
            if not hit:
                out.append(f"  place, {agent(p, self.text)}: no session in these days had lessons placed")
                continue
            estimate = sum(size * n for size, n in hit) / CHARS_A_TOKEN
            out += wrapped(
                f"place, {agent(p, self.text)}, an estimate: about {short(estimate)} tokens "
                f"({pct(estimate, f.total)}; inside the counts above), in {sum(n for _s, n in hit):,} calls "
                f"of {len(hit):,} sessions that had lessons placed. The rule: characters placed (the start "
                f"log) / {CHARS_A_TOKEN} = tokens, times the model calls of those sessions. Not a count.",
                "  ",
                "    ",
            )
        return out

    def all_runs_files(self) -> list[str]:
        if not self.args.runs:
            return []
        out = ["Runs files (written by the cost command from the log; not in the counts above):"]
        for number, path in enumerate(self.args.runs, start=1):
            got = rd.runs_file(Path(path).expanduser())
            if got["problem"]:
                out.append(f"  runs file {number}: {got['problem']}")
                continue
            start, end = self.w["start"].isoformat(), self.w["end"].isoformat()
            rows = [r for r in got["rows"] if start <= r["day"] <= end]
            by: dict[str, int] = collections.Counter()
            for r in rows:
                by[r["class"]] += sum(int(r["usage"].get(k, 0)) for k in rd.USAGE)
            largest = sorted(by.items(), key=lambda kv: -kv[1])
            parts = ", ".join(f"{self.run_class(k)} {short(v)}" for k, v in largest)
            line = f"runs file {number}: {len(rows):,} lines in these days; {parts or 'no tokens'}"
            if got["skipped"]:
                line += f"; {got['skipped']:,} lines did not read"
            out += wrapped(line, "  ", "    ")
            ended = [r for r in rows if r.get("outcome") in ("nothing", "work") and r["class"] == "scheduled"]
            if ended:
                quiet = sum(1 for r in ended if r["outcome"] == "nothing")
                out.append(f"    scheduled lines that ended with nothing: {quiet:,} of {len(ended):,}")
        return out

    def run_class(self, kind: str) -> str:
        """A class of call of a runs file, its task by the page's rule for a recorded label."""
        if kind.startswith(rd.AUXILIARY):
            return f"{rd.AUXILIARY} {self.found.task_label(kind.removeprefix(rd.AUXILIARY).strip())}"
        return rd.receipt_class(kind, self.text)

    def all_words(self) -> list[str]:
        out = ["Words:"]
        for text in (
            "You typing: sessions a person (or their own program) started, on any channel.",
            "Handed on: work one agent handed to another: task-board workers and helpers an agent started.",
            "Scheduled: the runs of scheduled jobs.",
            "On its own: calls an agent makes by itself (reviews after a chat, titles, summaries when a chat "
            "gets long, this add-on's check).",
            "Read from the cache: tokens the plan had already seen; plans may weigh them less.",
            "Pre-check: a script or monitor the harness runs before a job, to wake the model or not.",
            "Refused call: a call the plan turned away for a rate or usage limit (HTTP 429). The harness "
            "writes a line for each retry of a call; the retries of one call count once.",
            "Refused start: a start of a task-board task that the plan turned away; one start can hold "
            "several refused calls.",
            f"The setting for background reviews: {REVIEW_SETTING} in the agent's config.yaml.",
        ):
            out += wrapped(text, "  ", "    ")
        return out

    def all_unknowns(self) -> list[str]:
        return [
            "What this page does not know:",
            "  - How large your plan's window is, and how it weighs cached tokens.",
            "  - What a job looks at, and whether the work would hold after a cut.",
            "  - A refusal the harness got past at once (another key, a fallback) may not be logged as one.",
            "  - The weekly receipt counts from the log; this page counts from the database, so the",
            "    two totals can differ.",
            "The page changes nothing on the agent.",
        ]


# --- The command ---------------------------------------------------------------------------------------


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="satis_counter.where", description=(__doc__ or "").split("\n\n")[0])
    p.add_argument(
        "--home", action="append", help="a Hermes home: every profile in it is read (default ~/.hermes)"
    )
    p.add_argument("--state-db", action="append", metavar="FILE", help="one profile's database (repeatable)")
    p.add_argument("--runs", action="append", metavar="FILE", help="a cost runs.jsonl (shown with --all)")
    p.add_argument("--days", type=int, default=14, help="days counted, up to --to (default 14)")
    p.add_argument("--to", metavar="DAY", help="the last day counted, YYYY-MM-DD (default: today)")
    p.add_argument("--all", action="store_true", help="also every job, each agent and the rest")
    p.add_argument("--since", metavar="DAY", help="with --all: the jobs before DAY and from DAY on")
    p.add_argument("--with-text", action="store_true", help="print job and profile names (your words)")
    p.add_argument(
        "--dir",
        help="also write the page, and a record for the next page, into <dir>/where/ "
        "(nothing is written without it)",
    )
    p.add_argument(
        "--json", action="store_true", help="the page's numbers as one JSON object (schema satis.where/1)"
    )
    p.add_argument(
        "--ask",
        type=int,
        metavar="N",
        help="print only a message to paste to your agent: it asks for cut N of the page (1: the first)",
    )
    p.add_argument(
        "--share",
        action="store_true",
        help="the page's numbers as a short block that is safe to paste: no name, no path, no text",
    )
    p.add_argument(
        "--shadow-log",
        metavar="FILE",
        help="with the cuts: what a pre-check in shadow would have skipped",
    )
    p.add_argument(
        "--sample",
        action="store_true",
        help="print the page on a made-up home, then remove it; nothing of yours is read",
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


def _date(value: str, what: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise WhereError(f"{what} takes a day like 2026-12-01") from None


def window(args: argparse.Namespace) -> dict[str, Any]:
    if not 1 <= args.days <= 3660:
        raise WhereError("--days takes a whole number from 1 to 3660")
    end = _date(args.to, "--to") if args.to else date.fromtimestamp(time.time())
    try:
        start = end - timedelta(days=args.days - 1)
        start_ts, end_ts = rd.day_start(start), rd.day_start(end + timedelta(days=1))
    except (OverflowError, ValueError, OSError):
        raise WhereError("--to and --days give days outside the calendar") from None
    if args.since:
        since = _date(args.since, "--since")
        if not start <= since <= end:
            raise WhereError(f"--since must be a day of this page ({start} to {end})")
        args.since = since.isoformat()
    return {
        "start": start,
        "end": end,
        "days": args.days,
        "start_ts": start_ts,
        "end_ts": end_ts,
        "now": min(time.time(), end_ts),
        "twice": 0,
    }


def ask(made: Page, n: int, home: str | None = None) -> int:
    """`--ask N`: the message for cut `n` of the page on standard output, one line before it on standard
    error. `home`: the home its commands name, when it is not the one the page was given (the sample)."""
    from . import where_ask

    made.lines()  # fills `made.named`, as the page does: the same cuts in the same order
    items = cut_items(made.found, frozenset(made.named))[:CUTS]
    problem = None
    if not 1 <= n <= len(items):
        k = len(items)
        problem = f"the page names {k} cut{'s' * (k != 1)}" if k else "the page names no cut"
    elif not CRON_ID.fullmatch(items[n - 1]["job"]["id"]):
        problem = "the id of this cut's job is not of the harness's shape: no command can name it"
    elif items[n - 1]["job"]["profile"]["home"] is None:
        problem = "this cut is from a --state-db file: --ask needs the job's Hermes home (--home)"
    if problem is not None:
        print(f"satis_counter.where: {problem}", file=sys.stderr)
        return 2
    item = items[n - 1]
    print(where_ask.head(item, n, made.text), file=sys.stderr, flush=True)
    sys.stdout.write(where_ask.message(made, item, home))
    return 0


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    if args.share and (option := refused_with_share(args)):
        print(
            f"satis_counter.where: --share prints a block of numbers only: run it without {option}",
            file=sys.stderr,
        )
        return 2
    if args.ask is not None and (option := refused_with_ask(args)):
        print(
            f"satis_counter.where: --ask prints a message only: run it without {option}",
            file=sys.stderr,
        )
        return 2
    if args.sample:
        alone = not (args.home or args.state_db or args.runs or args.to or args.since or args.dir or args.all)
        if not alone or args.days != 14 or args.shadow_log or args.json:
            print("satis_counter.where: --sample takes only --with-text", file=sys.stderr)
            return 2
        from . import where_sample

        if args.share:
            return where_sample.share()
        if args.ask is not None:
            return where_sample.ask(args.ask, args.with_text)
        sys.stdout.write(where_sample.page(args.with_text))
        return 0
    if (args.reader == "claude-code") != bool(args.projects) or (args.helper_usage and not args.projects):
        print(
            "satis_counter.where: --reader claude-code needs --projects FOLDER [FOLDER ...] (no folder is "
            "read by default); --projects and --helper-usage are for that reader only",
            file=sys.stderr,
        )
        return 2
    if args.reader == "claude-code" and (
        args.home or args.state_db or args.runs or args.since or args.dir or args.json or args.shadow_log
    ):
        print(
            "satis_counter.where: --home, --state-db, --runs, --since, --dir, --json and --shadow-log "
            "are for the Hermes reader",
            file=sys.stderr,
        )
        return 2
    if args.reader == "claude-code":
        from . import where_claude

        return where_claude.main(args)
    try:
        w = window(args)
        profiles, w["twice"] = read(args, w["start_ts"], w["end_ts"])
        w["board"] = read_boards(args, profiles, w["start_ts"], w["end_ts"])
    except WhereError as error:
        told = instead() if isinstance(error, NoHome) else []
        print("\n".join([f"satis_counter.where: {error}", *told]), file=sys.stderr)
        return 2
    made = Page(profiles, args, w)
    if args.share:
        from . import where_share

        return where_share.run(made)
    if args.ask is not None:
        return ask(made, args.ask)
    out = Path(args.dir).expanduser() / "where" if args.dir else None
    if out is not None:
        made.previous = last.read(out)
    if args.json:
        page = json.dumps(made.data(), sort_keys=True, indent=1) + "\n"
    else:
        page = "\n".join(made.lines()) + "\n"
    print(page, end="")
    if out is not None:
        try:
            cost.own_folder(out.parent)
            os.makedirs(out, mode=0o700, exist_ok=True)
            if args.json:
                path = out / "where.json"
            else:
                path = out / f"where-{w['end'].isoformat()}{'-all' if args.all else ''}.txt"
            cost.replace_file(path.with_suffix(".tmp"), path, page)
        except OSError as error:
            print(f"satis_counter.where: the page could not be written into --dir ({type(error).__name__})",
                  file=sys.stderr)  # fmt: skip
            return 1
        try:
            last.write(out, made)
        except OSError as error:
            print(f"satis_counter.where: the record for the next page could not be written into --dir "
                  f"({type(error).__name__})", file=sys.stderr)  # fmt: skip
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
