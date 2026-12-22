"""Which silent runs only read: the rule behind a pre-check cut of `satis_counter.where`, and its replay.

A scheduled run that ends with the agent's "nothing to report" mark sent nothing. It may still have
done its work: written a file, kept a record, sent through a tool. The harness's mark does not say, the
record of the run's tool calls mostly does. So a silent run is one of three:

- quiet: every tool call it made is on `READS`, the tools that only read (or it called none);
- acted: any other call. A command runner is always here: its name does not say whether it wrote;
- unseen: its calls cannot be read (no session found for it, a session of it with no stored row of the
  model, a table or a value of another shape).

A run read from the per-fire file has no session id there: every session that can be it is looked at, and
the run is quiet only when all of them are; when they disagree it is unseen.

Only quiet runs count toward a cut. The figure a cut gives is a replay of that rule over the job's own
record: what the quiet runs of the last 14 days cost (the last 30 beside it). It is the most a pre-check
could have saved, since a pre-check has to tell those runs beforehand.

Read from `messages` in `state.db`, read-only: the column `tool_calls` of the model's rows, for the
sessions of silent runs only. The names of the calls are kept, and only those on `READS` and `KNOWN`, any
other as `OTHER`; arguments are dropped as each row is read. This reads its own 30 days whatever the
page's `--days` is, and only for a profile that has a silent run.
"""

from __future__ import annotations

import bisect
import collections
import json
import math
from collections.abc import Callable, Iterable
from typing import Any

from . import where_read as rd
from .weights import weighted

#: The tools that only read, from the harness's tools reference
#: (hermesagent.com/docs/reference/tools-reference, read 2026-12-21). A name is added only when that
#: reference says the tool cannot change anything. A tool that can read and change (a job, a to-do list, a
#: process, the memory), every command runner, browser, plugin or MCP tool and every unknown name stays off.
READS = frozenset(
    {
        "read_file", "search_files", "web_search", "web_extract", "x_search", "session_search",
        "skills_list", "skill_view", "vision_analyze", "video_analyze", "a2a_discover", "a2a_list",
        "a2a_history", "kanban_show", "kanban_list", "kanban_attachments",
    }
)  # fmt: skip
#: The harness's own tools that are no readers: `--all` prints these names beside those of `READS`. Any other
#: name (a plugin's, a connected server's) can be private: it is counted as `OTHER` and never printed.
KNOWN = frozenset(
    {
        "terminal", "execute_code", "write_file", "patch", "memory", "send_message", "delegate_task",
        "cronjob_manage", "process_manage", "todo_list", "skill_manage", "text_to_speech", "image_generate",
    }
)  # fmt: skip
OTHER = "other"
#: At most this many tools are named in the line of `--all`.
TOOLS_LISTED = 12
QUIET, ACTED, UNSEEN = "quiet", "acted", "unseen"
#: The replay's days, and the longer look beside it.
REPLAY_DAYS, REPLAY_DAYS_LONG = 14, 30
#: A cut needs at least this many quiet runs in the last REPLAY_DAYS days. Chosen, not measured.
QUIET_MIN = 3
#: At most this many reading tools are named in a cut.
TOOLS_NAMED = 4
DAY = 86400
#: Background tasks that cannot change anything of the person's (a title, a summary, the cache, this
#: add-on's check). A run with a side call of another task (a plugin's) is not known to only read.
SIDE_TASKS = frozenset({"title_generation", "compression", "cache_warm", rd.CHECK_TASK})
#: A run's session may start this many seconds before the start its line gives; and any time until its end.
SLACK = 60


def classify(names: Iterable[str]) -> str:
    return QUIET if all(name in READS for name in names) else ACTED


def names_of(raw: Any) -> list[str] | None:
    """The names in one stored `tool_calls` value; None when it is there and does not read."""
    if raw is None or raw == "":
        return []
    try:
        calls = json.loads(raw)
    except (ValueError, TypeError, RecursionError):
        return None
    if calls is None:
        return []
    if not isinstance(calls, list):
        return None
    names = []
    for call in calls:
        function = call.get("function") if isinstance(call, dict) else None
        name = function.get("name") if isinstance(function, dict) else None
        if not isinstance(name, str) or not name.strip():
            return None
        names.append(name.strip())
    return names


def read_calls(p: dict[str, Any], roots: set[str]) -> dict[str, list[str]]:
    """Per run (its root session): the names of the tools called in it and in the sessions it went on in.
    A run that cannot be read is absent: also one of whose sessions called the model and has no stored
    row of it, since its calls are not known rather than none, and one with a session hanging on it that
    is no part of the run as this reads it. A row that a session of the run holds again (a compaction
    copies them) counts once."""
    root_of = p.get("root_of", {})
    members = [sid for sid, root in root_of.items() if root in roots]
    found: dict[str, list[str]] = {}
    hanging = [s for sid, s in p["sessions"].items() if s["parent"] in root_of and sid not in root_of]
    broken = {root_of[s["parent"]] for s in hanging if s["source"] != "subagent"}
    helped = {root_of[s["parent"]] for s in hanging if s["source"] == "subagent"}
    used = {r["sid"] for r in p["rows"] if r["task"] in rd.CONVERSATION_TASKS and rd.tokens(r)}
    used |= {sid for sid in members if p["sessions"].get(sid, {}).get("calls")}
    stored: set[str] = set()
    # by the row's hash, not its text: how often a session holds it, and the most a session of the run does
    held_in: collections.Counter[tuple[str, int]] = collections.Counter()
    most: collections.Counter[tuple[str, int]] = collections.Counter()
    try:
        con = rd.open_ro(p["db"])
        try:
            if not {"session_id", "role", "tool_calls"} <= rd._columns(con, "messages"):
                return {}
            for i in range(0, len(members), 500):
                part = members[i : i + 500]
                query = (
                    "SELECT session_id, tool_calls FROM messages WHERE role = 'assistant' "  # noqa: S608
                    f"AND session_id IN ({', '.join('?' * len(part))})"
                )
                for sid, raw in con.execute(query, part):
                    stored.add(sid)
                    names, root = names_of(raw), root_of[sid]
                    if names is None:
                        broken.add(root)
                        continue
                    mine, row = found.setdefault(root, []), hash(raw)
                    held_in[(sid, row)] += 1
                    if held_in[(sid, row)] > most[(root, row)]:
                        most[(root, row)] += 1
                        mine.extend(names)
        finally:
            con.close()
    except rd.DB_ERRORS:
        return {}
    broken |= {root_of[sid] for sid in members if sid in used and sid not in stored}
    # a helper's work is not read here: the call that started it says the run did more than read, and a
    # helper without such a call is a doubt
    broken |= {root for root in helped if "delegate_task" not in found.get(root, [])}
    return {root: names for root, names in found.items() if root not in broken}


def began(fire: dict[str, Any]) -> float | None:
    """When a fire's run started. A line's time is its run's end (read on seven real profiles, 2026-12-22:
    it stands one run's length after the session's start), so the start is the time less the length
    (`duration_ms`). Without a length: None, not known."""
    took = fire.get("took")
    if isinstance(took, bool) or not isinstance(took, (int, float)) or not 0 <= took < 1e10:
        return None
    return fire["t"] - took / 1000


def fits(fire: dict[str, Any]) -> tuple[float, float] | None:
    """Between which times a session of a fire can have started (from, before): any time in its run, so
    that a second session of a long run is looked at too. None when the run's start is not known."""
    start = began(fire)
    return None if start is None else (start - SLACK, fire["t"] + 1)


def pair(fires: list[dict[str, Any]], sessions: dict[str, float]) -> list[list[str]]:
    """For each of a job's fires (in time order) every session that can be its run (`fits`), none when
    there is no session left for it. More than one is a doubt, and a doubt is never a saving: the run is
    quiet only when all of them are (`look`)."""
    ordered = sorted(sessions.items(), key=lambda item: item[1])
    starts = [t for _sid, t in ordered]
    taken: set[int] = set()
    out: list[list[str]] = []
    for fire in fires:
        since, before = fits(fire) or (0, 0)
        near = range(bisect.bisect_left(starts, since), bisect.bisect_left(starts, before))
        free = [k for k in near if k not in taken]
        taken.update(free[:1])  # one session a fire: a line written twice has none for the second
        out.append([ordered[k][0] for k in near] if free else [])
    return out


def look(p: dict[str, Any], w: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """The jobs of a profile over the replay's own days (and the page's, when those go further back), as
    `where_read.jobs_of` gives them, each silent run with its class (`did`) and, when quiet, the names of
    its calls (`read_with`); `called` has, for each session it can be whose calls were read, how often each
    tool was called, by the names the page may print. Empty when the database does not read this time."""
    # a day more at the start, so that the first fire of the days still finds its session
    start = min(w["start_ts"], w["now"] - REPLAY_DAYS_LONG * DAY) - DAY
    long = rd.new_profile(p["name"], p["folder"], p["db"])
    rd.read_db(long, start, w["end_ts"])
    if long["problem"] is not None:
        return {}
    rd.read_fires(long, start, w["end_ts"])
    if long["fires"] is None:
        rd.read_replies(long)
    jobs = {j["id"]: j for j in rd.jobs_of(long, w)}
    for j in jobs.values():
        if long["fires"] is not None:
            j["runs"].sort(key=lambda f: f["t"])
            for fire, sids in zip(j["runs"], pair(j["runs"], long["runs"].get(j["id"], {})), strict=True):
                fire["roots"] = sids
        else:
            for run in j["runs"]:
                run["roots"] = [run["root"]]
    # What each run cost, from its own sessions' rows with its side calls in: exact, so nothing of another
    # run is taken for a quiet one's (the per-fire file has a run's main total only, or none).
    tokens: dict[str, float] = collections.defaultdict(float)
    cost: dict[str, float] = collections.defaultdict(float)
    reviewed: set[str] = set()
    unsure: set[str] = set()
    for r in long["rows"]:
        root = long["root_of"].get(r["sid"])
        if root is not None:
            tokens[root] += rd.tokens(r)
            cost[root] += weighted(r["usage"], r.get("model"))
            if r["task"] == rd.REVIEW_TASK:
                reviewed.add(root)  # a review can write the agent's memory: this run is not only reading
            elif r["task"] not in rd.CONVERSATION_TASKS and r["task"] not in SIDE_TASKS:
                unsure.add(root)
    silent = [f for j in jobs.values() for f in j["runs"] if f["outcome"] == "said nothing"]
    calls = read_calls(long, {root for f in silent for root in f["roots"]})
    for f in silent:
        mine = [calls.get(root) for root in f["roots"]]
        f["called"] = {
            root: collections.Counter(name if name in READS | KNOWN else OTHER for name in names)
            for root, names in zip(f["roots"], mine, strict=True)
            if names is not None
        }
        each = {
            ACTED
            if root in reviewed or (names is not None and classify(names) == ACTED)
            else UNSEEN
            if names is None or root in unsure
            else QUIET
            for root, names in zip(f["roots"], mine, strict=True)
        }
        # sessions that disagree are a doubt: not known, which is neither a saving nor "it wrote"
        f["did"] = each.pop() if len(each) == 1 else UNSEEN
        if f["did"] == QUIET:
            f["read_with"] = list(dict.fromkeys(name for names in mine for name in names or []))
            # of the sessions it can be, the cheapest: a doubt never makes the figure larger
            f["own"] = min((tokens.get(r, 0), cost.get(r, 0.0)) for r in f["roots"])
    first = dict(long["first_fires"]) if long["fires"] is not None else {}
    if long["fires"] is None:
        for sid, root in long.get("root_of", {}).items():
            started = long["sessions"].get(sid, {}).get("started")
            if sid == root and started is not None:
                job = long["job_of"][sid]
                first[job] = min(first.get(job, started), started)
    for job_id, j in jobs.items():
        j["first_run"] = first.get(job_id)
    return jobs


def attach(found: Any) -> None:
    """Once a page: every silent run of the page gets its class (`did`; None for every other run), and
    each profile with a silent run its jobs over the replay's days (`long_jobs`) and what the page's own
    silent runs called (`silent_calls`, by session: one that can be two runs is counted once)."""
    for p in found.read:
        if "long_jobs" in p:
            continue
        mine = [j for j in found.jobs if j["profile"] is p]
        silent = any(j["outcomes"]["said nothing"] for j in mine)
        p["long_jobs"] = look(p, found.w) if silent else {}
        p["silent_calls"] = {}
        for j in mine:
            seen: dict[float, str] = {}
            called: dict[float, dict[str, collections.Counter[str]]] = {}
            for f in p["long_jobs"].get(j["id"], {"runs": []})["runs"]:
                if f["outcome"] == "said nothing":
                    # two runs at one instant cannot be told apart: both take the class that is no cut
                    seen[f["t"]] = f["did"] if seen.get(f["t"], f["did"]) == f["did"] else UNSEEN
                    called.setdefault(f["t"], {}).update(f["called"])
            for f in j["runs"]:
                f["did"] = seen.get(f["t"], UNSEEN) if f["outcome"] == "said nothing" else None
                if f["did"] in (QUIET, ACTED):
                    p["silent_calls"].update(called[f["t"]])


def silent_tools(profiles: Iterable[dict[str, Any]]) -> tuple[list[dict[str, Any]], int]:
    """After `attach`: the tools the page's silent runs called (`tool`, `calls`, and in how many `runs`), the
    most called first and `OTHER` last, and how many of those runs called none. A run that could not be
    read is in neither."""
    calls: collections.Counter[str] = collections.Counter()
    runs: collections.Counter[str] = collections.Counter()
    without = 0
    for p in profiles:
        for called in p["silent_calls"].values():
            calls.update(called)
            runs.update(called.keys())
            without += not called
    order = sorted(calls, key=lambda name: (name == OTHER, -calls[name], name))
    return [{"tool": name, "calls": calls[name], "runs": runs[name]} for name in order], without


# --- What runs cost ------------------------------------------------------------------------------------


def spending(profiles: Iterable[dict[str, Any]], since: float, until: float) -> dict[str, dict]:
    """The tokens of each job's runs in these days, by (profile, job): `spent` all of them, `side` their
    side calls (background rows of the runs' sessions) only; each also weighed by list price. A run read
    from the per-fire file has its own total only, without its side calls; a gate that removes the run
    removes them too."""
    out: dict[str, dict] = {
        name: collections.defaultdict(float) for name in ("spent", "spent_weighted", "side", "side_weighted")
    }
    for p in profiles:
        for r in p["rows"]:
            job = p["job_of"].get(r["sid"])
            if job is None or not since <= r["t"] < until:
                continue
            key, tokens, weighed_ = (id(p), job), rd.tokens(r), weighted(r["usage"], r.get("model"))
            out["spent"][key] += tokens
            out["spent_weighted"][key] += weighed_
            if r["task"] not in rd.CONVERSATION_TASKS:
                out["side"][key] += tokens
                out["side_weighted"][key] += weighed_
    return out


def weighed(f: dict[str, Any], j: dict[str, Any]) -> float:
    """A run's tokens weighed by list price. A run read from the per-fire file has its total only: its
    tokens weighed at the job's own ratio of weighed tokens to tokens; a run with no tokens at all
    takes the job's mean, as its tokens do."""
    if f.get("weighted") is not None:
        return f["weighted"]
    job_weighted = j.get("weighted", 0.0)
    if f["tokens"] is not None and j["tokens"]:
        return f["tokens"] * job_weighted / j["tokens"]
    return job_weighted / j["count"] if j["count"] else 0.0


def runs_cost(
    picked: list[dict[str, Any]], every: list[dict[str, Any]], j: dict[str, Any], spend: dict[str, dict]
) -> tuple[float, float]:
    """The tokens of the runs `picked` of job `j`, and the same weighed by list price. `every`: all the
    job's runs in the days `spend` covers. A per-fire run with a total of its own gets the job's side
    calls a run (the file does not say which session a fire was), and its tokens are weighed at the ratio
    of the job's own calls without them; a run with no total takes the job's mean, side calls in."""
    mean = j["tokens"] / j["count"] if j["count"] else 0
    tokens = sum(f["tokens"] if f["tokens"] is not None else mean for f in picked)
    key = (id(j["profile"]), j["id"])
    side, side_weighted = spend["side"].get(key, 0), spend["side_weighted"].get(key, 0)
    own = [f for f in picked if f["weighted"] is None and f["tokens"] is not None]
    main = spend["spent"].get(key, 0) - side
    if not own or main <= 0:
        return tokens, sum(weighed(f, j) for f in picked)
    rest = [f for f in picked if f["weighted"] is not None or f["tokens"] is None]
    ratio = (spend["spent_weighted"][key] - side_weighted) / main
    cost = sum(weighed(f, j) for f in rest) + sum(f["tokens"] for f in own) * ratio
    return tokens + len(own) * side / len(every), cost + len(own) * side_weighted / len(every)


# --- The replay ----------------------------------------------------------------------------------------


def held(since: float, until: float, first: float | None) -> int:
    """The days from the later of `since` and `first` to `until`, a part of a day counted as a day, so
    that a short record never makes a day's figure larger than it was; at least 1."""
    start = since if first is None else max(since, first)
    return max(math.ceil(round((until - start) / DAY, 6)), 1)


def replay(j: dict[str, Any], now: float, days: int) -> dict[str, Any]:
    """The rule over the last `days` days of job `j` (a job of `look`): its runs that ended, how many
    were quiet, acted or unseen, and what the quiet ones cost."""
    since = now - days * DAY
    every = [f for f in j["runs"] if since <= f["t"] < now]
    silent = [f for f in every if f["outcome"] == "said nothing"]
    picked = [f for f in silent if f["did"] == QUIET]
    return {
        "days": days,
        "runs_ended": len(silent) + sum(f["outcome"] == "said something" for f in every),
        "only_read": len(picked),
        "acted": sum(f["did"] == ACTED for f in silent),
        "unseen": sum(f["did"] == UNSEEN for f in silent),
        "tokens": sum(f["own"][0] for f in picked),
        "days_held": held(since, now, j["first_run"]),
        # not in --json: the failed runs, the quiet runs, their weighed tokens, the last of them, older
        # runs on record, and in how many of them each tool was called
        "failed": sum(f["outcome"] == "failed" for f in every),
        "quiet": picked,
        "weighted": sum(f["own"][1] for f in picked),
        "last_quiet": max((f["t"] for f in picked), default=None),
        "older": j["first_run"] is not None and j["first_run"] < since,
        "tools": collections.Counter(name for f in picked for name in f["read_with"]).most_common(),
    }


def replays(j: dict[str, Any], now: float) -> tuple[dict[str, Any], dict[str, Any]] | None:
    """The replay of a page's job over REPLAY_DAYS and REPLAY_DAYS_LONG days; None when its record could
    not be read again."""
    long = j["profile"].get("long_jobs", {}).get(j["id"])
    if long is None:
        return None
    return replay(long, now, REPLAY_DAYS), replay(long, now, REPLAY_DAYS_LONG)


#: Under this share of the replay's figure a day, a lower recent one is said beside it.
SLOWER = 0.8


def rates(r: dict[str, Any], since: float, until: float, days: float) -> dict[str, Any]:
    """The figure a day of a replay `r`: the lower of two rates of its quiet runs, that of the replay's days
    and that of the page's recent days (`since` to `until`, `days` of them), so that a job which runs less
    often now is not forecast by its past. The weighed figure is the lower of its own two."""
    late = [f["own"] for f in r["quiet"] if since <= f["t"] < until]
    whole, lately = r["tokens"] / r["days_held"], sum(own[0] for own in late) / days
    return {
        "a_day": min(whole, lately),
        "weighted_a_day": min(r["weighted"] / r["days_held"], sum(own[1] for own in late) / days),
        "a_day_from": "recent" if lately < whole else "replay",
        "replay_a_day": whole,
        "recent_a_day": lately,
        "recent_days": max(round(days), 1),
    }


#: The keys of a replay that `--json` gives as they are (`tokens` rounded).
REPLAY_KEYS = ("days", "runs_ended", "only_read", "acted", "unseen", "tokens", "days_held")


def as_json(r: dict[str, Any] | None) -> dict[str, Any] | None:
    return None if r is None else {k: round(r[k]) for k in REPLAY_KEYS}


# --- Words ---------------------------------------------------------------------------------------------


def saved_said(
    r: dict[str, Any],
    longer: dict[str, Any],
    job: str,
    rate: dict[str, Any] | None,
    short: Callable[[float], str],
) -> str:
    """A cut's first sentences: what skipping the quiet runs would have saved, over 14 and 30 days, and
    the silent runs that are not counted. `rate` (`rates`): of a job that runs daily; None: said per run."""
    q = r["only_read"]
    much = f"about {short(r['tokens'] / q)} a run"
    if rate is not None:
        much = f"{short(rate['a_day'])} a day"
        if rate["recent_a_day"] < SLOWER * rate["replay_a_day"]:
            n = rate["recent_days"]
            much += (
                f", at the rate of its last {f'{n} days' if n != 1 else 'day'}; over the last {r['days']} "
                f"days it was {short(rate['replay_a_day'])} a day"
            )
    text = (
        f"Would have saved {much}: in the last {r['days']} days {q:,} of {r['runs_ended']:,} runs of {job} "
        f"sent nothing and only read ({short(r['tokens'])} tokens). "
    )
    holds = f"the record holds {longer['days_held']} day{'s' * (longer['days_held'] != 1)} of it"
    if r["older"]:
        text += (
            f"In the last {longer['days']} days: {longer['only_read']:,} of {longer['runs_ended']:,} "
            f"({short(longer['tokens'])} tokens{'' if longer['older'] else '; ' + holds}). "
        )
    else:
        text += f"{holds[0].upper()}{holds[1:]}. "
    if r["acted"]:
        unread = f", {r['unseen']:,} could not be read" if r["unseen"] else ""
        text += f"{r['acted']:,} more sent nothing but wrote, sent or ran something{unread}: not counted. "
    elif r["unseen"]:
        text += f"{r['unseen']:,} more sent nothing but could not be read: not counted. "
    return text


def tools_said(r: dict[str, Any]) -> str:
    """The tools the quiet runs called, with the number of those runs, most first: names of READS only,
    so never your words."""
    if not r["tools"]:
        return "They called no tool."
    return "They read with: " + ", ".join(f"{name} {n:,}" for name, n in r["tools"][:TOOLS_NAMED]) + "."


def silent_tools_said(tools: list[dict[str, Any]], without: int) -> str:
    """The line of `--all` under its table of jobs; empty when no silent run's calls were read."""
    if not tools and not without:
        return ""
    named = [f"{t['tool']} {t['calls']:,}" for t in tools if t["tool"] != OTHER][:TOOLS_LISTED]
    named += [f"other tools {t['calls']:,}" for t in tools if t["tool"] == OTHER]
    text = f"Tools the runs that sent nothing called: {', '.join(named) or 'none'}."
    if without:
        text += f" {without:,} run{'s' * (without != 1)} called no tool."
    return text


def fails_said(r: dict[str, Any], job: str) -> str:
    """The line for a job that is no cut because it failed more often than it ran quietly."""

    def times(n: int) -> str:
        return f"{n:,} time{'s' * (n != 1)}"

    return (
        f"{job}: it failed {times(r['failed'])} in the last {r['days']} days and ran quietly "
        f"{times(r['only_read'])}. Mend the failures first; not offered as a cut."
    )


def refused_said(r: dict[str, Any], job: str) -> str:
    """The line for a job that is no cut because its silent runs did something, or cannot be read."""
    silent = r["only_read"] + r["acted"] + r["unseen"]
    if not r["acted"] and not r["unseen"]:
        return (
            f"{job} sent nothing in {silent:,} of {r['runs_ended']:,} runs in the last {r['days']} days: too "
            "few to judge, so it is not offered as a cut."
        )
    what = f"{r['unseen']:,} of those could not be read"
    if r["acted"]:
        unread = f", {r['unseen']:,} could not be read" if r["unseen"] else ""
        what = f"{r['acted']:,} of those wrote, sent or ran something{unread}"
    return (
        f"{job} sent nothing in {silent:,} of {r['runs_ended']:,} runs in the last {r['days']} days, but "
        f"{what}: not offered as a cut."
    )
