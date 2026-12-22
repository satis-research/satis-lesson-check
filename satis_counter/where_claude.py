"""Where the tokens went, for Claude Code: the same one screen, from its session files.

    python3.12 -m satis_counter.where --reader claude-code --projects FOLDER [FOLDER ...]
        [--days 14] [--to DAY] [--helper-usage] [--with-text] [--all]

It calls no model, uses no network and writes nothing. It reads, read-only, only the project folders
named with `--projects` (a name, or a quoted pattern; none by default): the session files directly in
each (`<session id>.jsonl`, one JSON object a line), and only the token counts, the model's name, the
time and the marks of the model's answers in them; no text. The files of helper agents (`agent-*.jsonl`
in the folder or in `<session id>/subagents/`) are opened only with `--helper-usage`.

The layout is not documented by its vendor; what is read is what `satis/claude_code_import.py` states:
one answer is stored as several `assistant` lines that share `message.id` (its usage taken once, from
its last line that has one); `isSidechain` true marks a helper agent's line; the model `<synthetic>`
is the program's own note, not a model call. A line is read defensively: one that is not an object,
or an answer without what it needs, is counted and left out, never an error.

The page: the tokens in the days asked and a day, the split by kind of token, by model, main thread
against sub-agents, the largest projects and sessions (short ids: a hash of the name), the days with
the most tokens and up to four counts "worth a look". `--with-text` prints the folder's name and the
session's id instead of the hashes; `--all` adds the rest.
"""

from __future__ import annotations

import argparse
import collections
import glob
import hashlib
import json
import os
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from . import cost, where
from . import where_read as rd
from .weights import HOUR, cache_read_weight, family, prompt_factor, weighted

#: The four numbers an answer's `usage` records, in the page's order: fresh input, written to the
#: cache, read from the cache, output.
USAGE = ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens")
KINDS = ("fresh input", "written to cache", "read from cache", "output")
NOT_A_MODEL = "<synthetic>"
#: The rules of "worth a look". A rebuild: a main-thread call after a session's first that wrote more
#: to the cache than it read from it (the prompt paid again in full).
REBUILDS = 5
SUB_SHARE = 0.30
ONE_SESSION = 0.25
#: Long context: a main-thread call whose context (fresh input + written to cache + read from cache) is
#: above LONG_CONTEXT tokens; the rule holds when such calls are LONG_SHARE or more of the main thread's
#: prompt weighed by list price (`weights`). A count only: it says nothing of what a shorter one saves.
LONG_CONTEXT = 100_000
LONG_SHARE = 0.50
PROJECTS_SHOWN = 5
SESSIONS_SHOWN = 5
DAYS_SHOWN = 3
MODELS_SHOWN = 3
SESSIONS_ALL = 20
#: A name printed with --with-text is cut to this many characters; a model's name to MODEL_CUT.
NAME_CUT = 40
MODEL_CUT = 30
OTHER_MODEL = "other model"


def _usage(call: dict[str, Any]) -> dict[str, int]:
    """A call's four counts under Claude Code's key names, as `weights` reads them, and of its cache writes
    those kept for an hour."""
    return dict(zip(USAGE, call["usage"], strict=True)) | {HOUR: call["hour"]}


def _hour(usage: dict[str, Any]) -> int:
    """The cache-write tokens an answer's `usage` says are kept for an hour; 0 when it does not say it in
    the one form known (two whole numbers that together are not above the write's own count)."""
    split = usage.get("cache_creation")
    if not isinstance(split, dict):
        return 0
    five, hour = (split.get(f"ephemeral_{k}_input_tokens") for k in ("5m", "1h"))
    whole = _number(usage.get(USAGE[1])) or 0
    known = all(isinstance(n, int) and not isinstance(n, bool) and n >= 0 for n in (five, hour))
    return hour if known and five + hour <= whole else 0


def short_id(name: str) -> str:
    return hashlib.sha256(name.encode()).hexdigest()[:8]


def _cut(name: str, size: int) -> str:
    return name if len(name) <= size else name[: size - 1] + "~"


def _n(count: int, one: str, many: str | None = None) -> str:
    return f"{count:,} {one if count == 1 else (many or one + 's')}"


# --- Reading -------------------------------------------------------------------------------------------


def folders(names: list[str]) -> list[Path]:
    """The folders named, a pattern matched (folders only, sorted); a folder named twice is read once."""
    found: list[Path] = []
    for name in names:
        name = os.path.expanduser(name)
        if any(mark in name for mark in "*?["):
            found += sorted(Path(match) for match in glob.glob(name) if Path(match).is_dir())
        elif Path(name).is_dir():
            found.append(Path(name))
        else:
            raise where.WhereError("a folder given with --projects is not a folder")
    if not found:
        raise where.WhereError(
            "no folder matches the patterns given with --projects "
            "(Claude Code keeps them in ~/.claude/projects/)"
        )
    unique: dict[Path, Path] = {}
    for folder in found:
        unique.setdefault(folder.resolve(), folder)
    return list(unique.values())


def refuse_a_parent(named: list[Path], with_text: bool) -> None:
    """The folder that holds the project folders, given in place of them: one line, not "0 sessions"."""
    parent = cost.projects_parent(named, [str(folder) for folder in named], with_text)
    if parent:
        raise where.WhereError(parent)


def _lines(path: Path) -> Iterator[dict[str, Any] | None]:
    """Each line as an object, or None for one that is not; OSError when the file cannot be opened."""
    with open(path, encoding="utf-8", errors="replace") as f:
        for raw in f:
            if not raw.strip():
                continue
            try:
                line = json.loads(raw)
            except ValueError:
                yield None
                continue
            yield line if isinstance(line, dict) else None


def _time(line: dict[str, Any]) -> float | None:
    stamp = line.get("timestamp")
    if not isinstance(stamp, str):
        return None
    try:
        return rd.iso_time(stamp)
    except (ValueError, OverflowError, OSError):
        return None


def read_file(path: Path) -> dict[str, Any] | None:
    """One file's answers (id, the earliest time of its lines that have one, model and usage of the last
    that has them, the sidechain mark of the first), its first time and what was not read; None if it
    cannot be opened."""
    first: float | None = None
    bad = no_id = 0
    answers: dict[str, dict[str, Any]] = {}
    try:
        for line in _lines(path):
            if line is None:
                bad += 1
                continue
            t = _time(line)
            if first is None:
                first = t
            message = line.get("message")
            if line.get("type") != "assistant" or not isinstance(message, dict):
                continue
            if not isinstance(message.get("usage"), dict):
                continue
            key = message.get("id")
            if not isinstance(key, str):
                no_id += 1
                continue
            answer = answers.setdefault(
                key, {"id": key, "t": t, "model": None, "usage": {}, "side": line.get("isSidechain") is True}
            )
            if t is not None and (answer["t"] is None or t < answer["t"]):
                answer["t"] = t  # a line with no time does not hide one that has a time
            if isinstance(message.get("model"), str):
                answer["model"] = message["model"]
            if _counted(message["usage"]) or not answer["usage"]:
                answer["usage"] = message["usage"]  # a last line without a count does not erase one
    except OSError:
        return None
    return {"first": first, "bad": bad, "no_id": no_id, "answers": list(answers.values())}


def _counted(usage: dict[str, Any]) -> bool:
    """Whether an answer's `usage` holds at least one count that can be read."""
    return any(_number(usage.get(name)) is not None for name in USAGE)


def _number(value: Any) -> int | None:
    if not isinstance(value, int) or isinstance(value, bool):
        return None
    return value if 0 <= value <= cost.MOST_TOKENS else None


def read(args: argparse.Namespace, start_ts: float, end_ts: float) -> dict[str, Any]:
    """Every call counted in the days asked, and what was read and left out (numbers only)."""
    named = folders(args.projects)
    refuse_a_parent(named, args.with_text)
    sessions, helpers = [], []
    for n, folder in enumerate(named):
        stems = []
        for path in sorted(folder.glob("*.jsonl")):
            if not path.name.startswith("agent-") and path.is_file():
                sessions.append((n, path, path.stem))
                stems.append(path.stem)
        # The helper files as `claude_code_import.Scan.helper_files` names them.
        helpers += [(n, path) for path in sorted(folder.glob("agent-*.jsonl")) if path.is_file()]
        for stem in stems:
            below = folder / stem / "subagents"
            helpers += [(n, path) for path in sorted(below.glob("agent-*.jsonl")) if path.is_file()]
    found = {"folders": len(named), "names": [f.name for f in named], "calls": [], "first": {}}
    found |= {"bad": 0, "closed": 0, "no_id": 0, "no_time": 0, "dup": 0, "lacking": 0}
    found |= {"helper_files": len(helpers), "helpers_not_opened": 0 if args.helper_usage else len(helpers)}
    files = []
    for n, path, stem in sessions:
        data = read_file(path)
        if data is None:
            found["closed"] += 1
            continue
        files.append(((data["first"] is None, data["first"] or 0.0, stem), n, stem, False, data))
    files.sort(key=lambda item: item[0])
    for n, path in helpers if args.helper_usage else []:
        data = read_file(path)
        if data is None:
            found["closed"] += 1
            continue
        owner = path.parent.parent.name if path.parent.name == "subagents" else path.stem
        files.append(((), n, owner, True, data))
    # One call for each answer id, whatever the number of files that hold it: a resumed session is stored
    # again in a new file. The call is its first file's (session, helper or not); its time is the earliest
    # time of any copy; its usage and model are those of the last copy that holds a count. Only then are
    # the page's days applied, so a copy stored again on a later day does not move the call to that day.
    calls: dict[str, dict[str, Any]] = {}
    for at, (_, n, stem, helper, data) in enumerate(files):
        found["bad"] += data["bad"]
        found["no_id"] += data["no_id"]
        found["first"].setdefault((n, stem), data["first"])
        for answer in data["answers"]:
            call = calls.get(answer["id"])
            if call is None:
                first = {"side": helper or answer["side"], "session": (n, stem), "file": at}
                calls[answer["id"]] = answer | first
                continue
            found["dup"] += 1
            if answer["t"] is not None and (call["t"] is None or answer["t"] < call["t"]):
                call["t"] = answer["t"]
            # a copy that was cut inside the answer holds a part of its output: the fuller one is kept
            output = [_number(copy["usage"].get(USAGE[3])) or 0 for copy in (call, answer)]
            if _counted(answer["usage"]) and (output[1] >= output[0] or not _counted(call["usage"])):
                call["usage"] = answer["usage"]
                call["model"] = answer["model"] if answer["model"] is not None else call["model"]
    lacking: set[int] = set()  # the files (a call's first) with a call that lacked a count
    for call in calls.values():
        if call["model"] == NOT_A_MODEL:
            continue
        if call["t"] is None:
            found["no_time"] += 1
            continue
        if not start_ts <= call["t"] < end_ts:
            continue
        numbers = [_number(call["usage"].get(name)) for name in USAGE]
        if None in numbers:
            lacking.add(call["file"])
        usage = tuple(value or 0 for value in numbers)
        model = call["model"]
        label = _cut(model, MODEL_CUT) if model and rd.MODEL.fullmatch(model) else OTHER_MODEL
        # The weights' table name of the raw model name (`weights.family`), never printed: each
        # call is weighed by its own model's ratios, never a sum across models.
        found["calls"].append(
            {"t": call["t"], "model": label, "family": family(model), "usage": usage}
            | {"hour": _hour(call["usage"])}
            | {"tokens": sum(usage), "side": call["side"], "session": call["session"]}
            | {"project": call["session"][0]}
        )
    found["lacking"] = len(lacking)
    return found


# --- The page ------------------------------------------------------------------------------------------


class Page:
    def __init__(self, found: dict[str, Any], args: argparse.Namespace, w: dict[str, Any]):
        self.f, self.args, self.w = found, args, w
        calls = found["calls"]
        self.total = sum(c["tokens"] for c in calls)
        self.kinds = [sum(c["usage"][i] for c in calls) for i in range(4)]
        # Each call weighed by its own model (`weights`), then summed; the cache reads the same way.
        self.weighted = sum(weighted(_usage(c), c.get("family"), one_call=True) for c in calls)
        self.read_weighted = sum(
            c["usage"][2] * cache_read_weight(c.get("family")) * prompt_factor(_usage(c), c.get("family"))
            for c in calls
        )
        self.sub = sum(c["tokens"] for c in calls if c["side"])
        self.models = collections.Counter[str]()
        self.days = collections.Counter[str]()
        self.by_session = collections.Counter[tuple[int, str]]()
        self.by_project = collections.Counter[int]()
        self.project_sessions: dict[int, set[tuple[int, str]]] = collections.defaultdict(set)
        for c in calls:
            self.models[c["model"]] += c["tokens"]
            self.days[rd.local_day(c["t"]).isoformat()] += c["tokens"]
            self.by_session[c["session"]] += c["tokens"]
            self.by_project[c["project"]] += c["tokens"]
            self.project_sessions[c["project"]].add(c["session"])
        self.sessions = sorted(self.by_session, key=lambda s: (-self.by_session[s], short_id(s[1])))
        self.projects = sorted(self.by_project, key=lambda p: (-self.by_project[p], short_id(self.name(p))))
        self.rebuilds = self._rebuilds()
        self.long = self._long()

    def name(self, project: int) -> str:
        return self.f["names"][project]

    def project(self, project: int) -> str:
        name = self.name(project)
        return _cut(name, NAME_CUT) if self.args.with_text else short_id(name)

    def session(self, session: tuple[int, str]) -> str:
        return _cut(session[1], NAME_CUT) if self.args.with_text else short_id(session[1])

    def _rebuilds(self) -> dict[tuple[int, str], int]:
        main: dict[tuple[int, str], list[dict[str, Any]]] = collections.defaultdict(list)
        for c in self.f["calls"]:
            if not c["side"]:
                main[c["session"]].append(c)
        out = {}
        for session, calls in main.items():
            calls.sort(key=lambda c: c["t"])
            out[session] = sum(c["usage"][1] > c["usage"][2] for c in calls[1:])
        return out

    def _long(self) -> dict[str, Any]:
        """The main thread's calls on a context above LONG_CONTEXT: their share of the main thread's
        prompt weight and of its context tokens, the sessions with one, and the largest context."""
        weight = long_weight = tokens = long_tokens = whole = 0.0
        sessions: set[tuple[int, str]] = set()
        largest: tuple[int, str] | None = None
        size = 0
        for c in self.f["calls"]:
            if c["side"]:
                continue
            context = sum(c["usage"][:3])
            kinds = _usage(c) | {USAGE[3]: 0}  # the prompt's kinds only
            prompt = weighted(kinds, c.get("family"), one_call=True)
            weight += prompt
            whole += weighted(_usage(c), c.get("family"), one_call=True)
            tokens += context
            if context > LONG_CONTEXT:
                long_weight += prompt
                long_tokens += context
                sessions.add(c["session"])
            # the largest single context; on a tie, the session whose short id sorts first
            if largest is None or (-context, short_id(c["session"][1])) < (-size, short_id(largest[1])):
                largest, size = c["session"], context
        return {
            "w": long_weight / weight if weight else 0.0,
            "t": long_tokens / tokens if tokens else 0.0,
            "weight": (long_weight, weight),
            "tokens": (long_tokens, tokens),
            "prompt": (weight, whole),
            "sessions": len(sessions),
            "largest": largest,
            "size": size,
        }

    # --- the lines

    def lines(self) -> list[str]:
        w, f = self.w, self.f
        title = f"Where the tokens went, Claude Code: {w['days']} days, {w['start']} to {w['end']}"
        out = [title + " (its session files)"]
        read = (
            f"Read: {_n(f['folders'], 'project folder')}, {_n(len(self.by_session), 'session')}, "
            f"{_n(len(f['calls']), 'model call')} in these days"
        )
        if f["helpers_not_opened"]:
            read += f"; {_n(f['helpers_not_opened'], 'helper file')} not opened"
        out += where.wrapped(read + ".", "", "  ")
        unread = f["bad"] or f["closed"] or f["no_id"] or f["no_time"]
        if unread or f["lacking"]:
            closed = f"{_n(f['closed'], 'file')} that could not be opened, " if f["closed"] else ""
            out += where.wrapped(
                f"Not read: {closed}{_n(f['bad'], 'line')} not JSON, {_n(f['no_id'], 'answer line')} with no "
                f"id, {f['no_time']:,} with no time; {_n(f['lacking'], 'file')} lacked a count (as 0).",
                "",
                "  ",
            )
        if not f["calls"]:
            where_ = "in what could be read of the folders" if unread else "in the folders read"
            out.append(f"Nothing to count: no model call in these days {where_}.")
            return out + (self.rest() if self.args.all else [])
        out += ["", *self.tokens(), "", *self.largest(), "", *self.worth()]
        if self.args.all:
            out += self.rest()
        else:
            out.append("The rest (every project, the 20 largest sessions, every day, the rules): --all")
        return out

    def tokens(self) -> list[str]:
        total, f = self.total, self.f
        out = [
            f"Tokens in these days: {where.short(total)}, {where.short(total / self.w['days'])} a day "
            "(M = million, k = thousand). Of them:"
        ]
        body = [
            [kind, where.short(n), where.pct(n, total)] for kind, n in zip(KINDS, self.kinds, strict=True)
        ]
        out += where.table(["", "", "share"], body)[1:]
        out += where.cache_cost_line(self.kinds[2], total, self.weighted, self.read_weighted)
        models = sorted(self.models, key=lambda m: (-self.models[m], m))
        parts = [f"{m} {where.short(self.models[m])} ({where.pct(self.models[m], total)})" for m in models]
        if len(models) > MODELS_SHOWN:
            rest = sum(self.models[m] for m in models[MODELS_SHOWN:])
            others = _n(len(models) - MODELS_SHOWN, "other model")
            parts = [*parts[:MODELS_SHOWN], f"{others} {where.short(rest)} ({where.pct(rest, total)})"]
        out += where.wrapped("By model: " + ", ".join(parts) + ".", "", "  ")
        main = total - self.sub
        sub, most = f"{where.short(self.sub)} ({where.pct(self.sub, total)})", ""
        if f["helpers_not_opened"]:
            # What was not opened is not zero: the sub-agents' figure is a floor, the main thread's
            # share a ceiling.
            left = f"{_n(f['helpers_not_opened'], 'helper file')} not opened (--helper-usage)"
            sub, most = f"at least {sub}, {left}" if self.sub else f"not counted, {left}", "at most "
        text = f"Sub-agents: {sub}; the main thread: {where.short(main)} ({most}{where.pct(main, total)})."
        return out + where.wrapped(text, "", "  ")

    def project_table(self, projects: list[int]) -> list[str]:
        body = [
            [
                self.project(p),
                where.short(self.by_project[p]),
                where.pct(self.by_project[p], self.total),
                f"{len(self.project_sessions[p]):,}",
            ]
            for p in projects
        ]
        return where.table(["project", "tokens", "share", "sessions"], body)

    def session_table(self, sessions: list[tuple[int, str]]) -> list[str]:
        body = []
        for s in sessions:
            first = self.f["first"].get(s)
            day = rd.local_day(first).isoformat() if first is not None else "-"
            body.append(
                [
                    self.session(s),
                    where.short(self.by_session[s]),
                    where.pct(self.by_session[s], self.total),
                    self.project(s[0]),
                    day,
                ]
            )
        return where.table(["session", "tokens", "share", "project", "first day"], body)

    def largest(self) -> list[str]:
        days = sorted(self.days, key=lambda d: (-self.days[d], d))[:DAYS_SHOWN]
        return [
            f"Largest projects (of {len(self.projects)}):",
            *self.project_table(self.projects[:PROJECTS_SHOWN]),
            f"Largest sessions (of {len(self.sessions)}):",
            *self.session_table(self.sessions[:SESSIONS_SHOWN]),
            "Days with the most tokens: " + ", ".join(f"{d} {where.short(self.days[d])}" for d in days) + ".",
        ]

    def held(self) -> list[str]:
        """The rules that hold, as sentences, in their order."""
        out = []
        rebuilt = sorted(
            (s for s, n in self.rebuilds.items() if n >= REBUILDS),
            key=lambda s: (-self.rebuilds[s], short_id(s[1])),
        )
        if rebuilt:
            most = rebuilt[0]
            out.append(
                f"Cache rebuilt {REBUILDS} or more times in a session: {_n(len(rebuilt), 'session')} "
                f"(most: session {self.session(most)}, {self.rebuilds[most]:,} times)."
            )
        if self.total and self.sub / self.total >= SUB_SHARE:
            out.append(
                f"Sub-agents took {where.pct(self.sub, self.total)} of all tokens "
                f"(the rule: {SUB_SHARE:.0%} or more)."
            )
        top = self.sessions[0] if self.sessions else None
        if len(self.sessions) >= 2 and top and self.by_session[top] / self.total >= ONE_SESSION:
            out.append(
                f"One session took {where.pct(self.by_session[top], self.total)} of all tokens: "
                f"session {self.session(top)} (project {self.project(top[0])})."
            )
        long = self.long
        if long["w"] >= LONG_SHARE and long["largest"] is not None:
            out.append(
                f"Long context: calls on a context above {where.short(LONG_CONTEXT)} were "
                f"{where.pct(*long['weight'])} of the main thread's prompt cost "
                f"({where.pct(*long['tokens'])} of its prompt tokens), in {_n(long['sessions'], 'session')} "
                f"(largest: session {self.session(long['largest'])}, {where.short(long['size'])}). "
                f"The main thread's prompt was {where.pct(*long['prompt'])} of its cost."
            )
        return out

    def worth(self) -> list[str]:
        out = ["Worth a look (counts on these days, not advice):"]
        held = self.held()
        for i, sentence in enumerate(held, start=1):
            out += where.wrapped(sentence, f"  {i}. ", "     ")
        if not held:
            out.append("  Nothing here met the four rules (--all says what they are).")
        return out

    def rest(self) -> list[str]:
        f, total = self.f, self.total
        out = [""]
        if f["calls"]:
            top = self.sessions[0]
            rebuilt = sum(n >= REBUILDS for n in self.rebuilds.values())
            out += [
                f"Every project ({len(self.projects)}):",
                *self.project_table(self.projects),
                f"The largest sessions, {SESSIONS_ALL} at most (of {len(self.sessions)}):",
                *self.session_table(self.sessions[:SESSIONS_ALL]),
                "Every day with a model call:",
                *(f"  {d}  {where.short(self.days[d])}" for d in sorted(self.days)),
                "The rules (counts on these days):",
                *where.wrapped(
                    "Cache rebuilt: a main-thread call after a session's first that wrote more to the cache "
                    "than it read from it (the prompt paid again in full). It holds for a session with "
                    f"{REBUILDS} or more. Sessions it holds for: {rebuilt:,}.",
                    "  1. ",
                    "     ",
                ),
                *where.wrapped(
                    f"Sub-agents: their share of all tokens, {SUB_SHARE:.0%} or more. "
                    f"Their share: {where.pct(self.sub, total)}.",
                    "  2. ",
                    "     ",
                ),
                *where.wrapped(
                    f"One session: the largest session's share of all tokens, {ONE_SESSION:.0%} or more, "
                    f"with 2 sessions or more. Its share: {where.pct(self.by_session[top], total)}, "
                    f"of {_n(len(self.sessions), 'session')}.",
                    "  3. ",
                    "     ",
                ),
                *where.wrapped(
                    "Long context: the main thread's calls on a context (fresh input + written to cache "
                    f"+ read from cache) above {LONG_CONTEXT:,} tokens; their share of the main thread's "
                    f"prompt weighed by list price, {LONG_SHARE:.0%} or more. Every call reads its whole "
                    "context again. A new session, or Claude Code's own compact command, starts from a "
                    "smaller one; whether the work holds from a smaller context is not measured here. "
                    f"Their share: {where.pct(*self.long['weight']) if self.long['weight'][1] else '0%'}.",
                    "  4. ",
                    "     ",
                ),
            ]
        out.append(f"Not counted again: answers already counted in an earlier file: {f['dup']:,}.")
        return out + where.wrapped(
            "The page reads token counts only: no text, no prompt, no reply. The file layout is not "
            "documented by its vendor and can change.",
            "",
            "",
        )


def main(args: argparse.Namespace) -> int:
    try:
        w = where.window(args)
        found = read(args, w["start_ts"], w["end_ts"])
    except where.WhereError as error:
        print(f"satis_counter.where: {error}", file=sys.stderr)
        return 2
    print("\n".join(Page(found, args, w).lines()))
    return 0
