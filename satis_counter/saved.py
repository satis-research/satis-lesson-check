"""What a change to a scheduled job saved: a before/after count on one agent, not an experiment.

    python3.12 -m satis_counter.saved note --home ~/.hermes --dir ~/agent-counter --job ID --what WHAT
        [--from satis|elsewhere] [--day YYYY-MM-DD] [--note TEXT]
    python3.12 -m satis_counter.saved --dir ~/agent-counter [--home ~/.hermes] [--changes FILE]
        [--before-days 14] [--until YYYY-MM-DD] [--check-log FILE] [--lessons-file FILE]
        [--place-sections 1] [--with-text] [--json] [--write]

Recording a change: `note`, with the short id the token page (`satis_counter.where`) printed for the
job. It finds the job in the home's profiles as the token page does, brings the cost record in
`--dir` up to date from that job's profile (what `satis_counter.cost --state-db` does; a folder whose
record is another profile's is refused), and appends one line to `<dir>/changes.jsonl` (made
readable by you only): the job's name as the cost record has it, `what`, `from` and the day (today
unless `--day`). When the job is one of the token page's cuts now, `from` is "satis" unless you say
`--from elsewhere`, and the line carries the page's forecast: `{"tokens_a_day": N, "kind": ...,
"window_days": 3, "basis": "a_day"}` (for a cut the page words per run, `basis` "a_run" and
`tokens_a_run`; for a trade, `basis` "trade" and `tokens_a_day` null). Any other job is "elsewhere"
unless you say `--from satis`, with no forecast. It prints the job by its short id, never its name,
and the command to run in a week. A Hermes home only.

It reads only: `<dir>/cost/runs.jsonl` and `<dir>/cost/coverage.json` (written by
`python3.12 -m satis_counter.cost`), your changes file (`--changes`, default `<dir>/changes.jsonl`) and,
for the add-on's own use, the nightly review's `<dir>/usage.jsonl`, the check's log (`--check-log`)
and your lesson file (`--lessons-file`). It calls no model and uses no
network. It writes nothing unless `--write` is given: then `<dir>/saved/days.jsonl`, one line per job
and day after a change (readable by you only), rewritten whole each time.

Or write the line yourself. The changes file is yours, one JSON object a line: `{"day":
"2026-12-05", "job": "<the job's name as the cost record has it>", "what": "gate" | "model" |
"schedule" | "prompt" | "stopped" | "other", "from": "satis" | "elsewhere", "note": "<optional>",
"forecast": <optional, as `note` writes it>}`. `from` says whether a Satis page proposed the change.
In a line you write it has no default, so nothing is credited to Satis unless you say so. A faulty
line stops the command with its line number and the field, never the line's content.

With `--home`, the page first brings the cost record up to date from the profile that ran the
changed jobs, as `note` does. The forecast beside the measured: for a job whose first change carries
a forecast in tokens a day, one line sets it beside the median of what the after days saved and how
many of them were below every before day (with fewer than 3 after days: too few to compare). Two
numbers side by side; nothing here says whether the forecast was right.

What a line means. Only a job's scheduled runs are counted. A day's tokens are the four token counts
of the job's runs that day (input, cache write, cache read, output); `uncached` leaves out the cache
reads. Fires are the distinct runs that day (a line written before lines carried a run's mark counts
as one). A day the record covers with no run is 0 fires and 0 tokens, from the job's first day in the
record on. The before days are the up to `--before-days` covered days before the job's first change
that are not before its first day in the record (a job made halfway through the record did not run
0 times before it existed); with fewer than 3 the job is listed as "too few days before" and is in
no sum. The day of a change is in neither window. Every later covered day up to `--until`
that is not the day of another change of the job is an after day, under all the job's changes made
by then (without `--until` the page stops the day before the record's last day, which the nightly
count leaves a part of a day): a second change does not split the saving, the days after it go
to both together. Saved on
a day is the median of the before days less that day; it can be negative. A day below every before
day is counted apart: a day inside the before days' spread looks like an ordinary day. A day is
credited to "satis" only when every change in force came from a Satis page, to "both" when some did.

The add-on's own use, on the days credited to "satis", has three parts. The nightly review: its
tokens, read as the weekly receipt reads them. The check: its asks before a tool call and its prompt
characters from its log, over `CHARS_PER_TOKEN`. The placed lessons: when the start log
(`starts.jsonl` beside `--check-log`) can be read, about the characters placed in each session over
`CHARS_PER_TOKEN`, times that session's model calls on those days (the cost record's lines of the
session whose class does not start with "auxiliary"), as the token page counts it; a session given no
lessons (held out, a skipped platform) counts nothing. Without a start log: at most the characters of
the block(s) the add-on builds from the lesson file as it is today, over `CHARS_PER_TOKEN`, times the
agent's model calls on those days; an upper bound, since after a session's first call the block is
mostly read from the cache, and the file may have held fewer lessons on those days. A part whose file
is not given or cannot be read is "not known". The net line is the saving credited to "satis" less
the parts that are known; when a part is not known it says so and names it. Not counted: the
check's answers, which its log does not record.

Limits. This is a before/after count on one agent, not an experiment: nothing was held back to
compare with, and a job's work varies from day to day. Tokens only, no `--prices`: the receipt's
pricing works on the cost ledger's rows, whose reader drops the run marks fires are counted by, so a
"model" change shows here as tokens, not money. Nothing here says the work stayed as good.
"""

from __future__ import annotations

import sys

if __name__ == "__main__" and sys.version_info < (3, 11):
    # Any Python 3 reads this far, so an old `python3` gets one line and no traceback
    # (everything below needs 3.11 or later).
    sys.stderr.write(
        "satis_counter.saved: not run: Python %d.%d; this command needs 3.11 or later "  # noqa: UP031
        "(run it as `/full/path/to/pythonX.Y -m satis_counter.saved ...` with a newer Python)\n"
        % sys.version_info[:2]
    )
    sys.exit(2)

import argparse
import collections
import contextlib
import io
import json
import os
import re
import shlex
import sqlite3
import statistics
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from . import cost, receipt
from .cost import CostError, _usage

WHATS = ("gate", "model", "schedule", "prompt", "stopped", "other")
FROMS = ("satis", "elsewhere")
HEADINGS = ("satis", "elsewhere", "both")
#: Under this many before days a job's saving is not reckoned.
MIN_BEFORE = 3
#: At most this many covered days before a job's first change are its before days (--before-days).
BEFORE_DAYS = 14
#: Under this many after days a forecast is not set beside what was measured.
MIN_AFTER = 3
#: At most this many of the record's job names, with --with-text, beside a job not in it.
RECORD_JOBS_SHOWN = 10
COUNTS = tuple(_usage(0, 0, 0, 0))
_DAY = re.compile(r"\d{4}-\d\d-\d\d")
NOT_COUNTED = ("  Not counted: the check's answers, which its log does not record.",)
#: The parts of the add-on's own use, in the order the page gives them.
#: The start log `place` writes beside the check's log (`satis_lesson_check.core.STARTS_LOG`).
STARTS_LOG = "starts.jsonl"
PARTS = (("review", "the nightly review"), ("check", "the check"), ("placed", "the placed lessons"))
CLOSING = (
    "This is a before/after count on one agent, not an experiment: nothing was held back to compare.",
    "A job's work varies from day to day: a day inside the before days' spread is like an ordinary one.",
    "Nothing here says the work stayed as good.",
)


def _date(value: Any) -> date | None:
    if isinstance(value, str) and _DAY.fullmatch(value):
        try:
            return date.fromisoformat(value)
        except ValueError:
            return None
    return None


def _span(first: date, last: date) -> list[date]:
    return [first + timedelta(days=i) for i in range((last - first).days + 1)]


def _number_or_none(value: Any) -> bool:
    return value is None or (isinstance(value, (int, float)) and not isinstance(value, bool))


def _forecast_a_day(change: dict[str, Any]) -> float | None:
    """The tokens a day the token page forecast for a change, when the change carries that number."""
    forecast = change.get("forecast")
    return forecast.get("tokens_a_day") if isinstance(forecast, dict) else None


def read_changes(path: Path) -> list[dict[str, Any]]:
    """The changes, in the file's order. Raises `CostError` naming a faulty line and field, never its text."""
    if not path.is_file():
        raise CostError("no changes recorded yet: record one with `saved note` (or give --changes FILE)")
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        raise CostError("the changes file cannot be read") from None
    changes = []
    for number, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        where = f"the changes file, line {number}"
        try:
            row = json.loads(line)
        except ValueError:
            row = None
        if not isinstance(row, dict):
            raise CostError(f"{where}: not a JSON object")
        if _date(row.get("day")) is None:
            raise CostError(f"{where}: `day` must be a date like 2026-12-05")
        if not isinstance(row.get("job"), str) or not row["job"].strip():
            raise CostError(f"{where}: `job` must be the job's name as the cost record has it")
        if row.get("what") not in WHATS:
            raise CostError(f"{where}: `what` must be one of {', '.join(WHATS)}")
        if row.get("from") not in FROMS:
            raise CostError(f'{where}: `from` must be "satis" or "elsewhere" (it has no default)')
        if row.get("note") is not None and not isinstance(row["note"], str):
            raise CostError(f"{where}: `note` must be text when given")
        forecast = row.get("forecast")
        if forecast is not None and (
            not isinstance(forecast, dict) or not _number_or_none(forecast.get("tokens_a_day"))
        ):
            raise CostError(f"{where}: `forecast` must be an object whose `tokens_a_day` is a number or null")
        changes.append(
            {"day": _date(row["day"]), "job": row["job"].strip(), "what": row["what"], "from": row["from"]}
            | {"note": row.get("note"), "line": number, "forecast": forecast}
            | {"shared_name": row.get("shared_name") is True}
        )
    if not changes:
        raise CostError("the changes file holds no change")
    return changes


def _coverage(folder: Path) -> tuple[date, date]:
    try:
        noted = json.loads((folder / "cost" / "coverage.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise CostError(
            f"no readable cost/coverage.json in --dir (run {receipt.COST_CMD} "
            "(your own folder if it differs))"
        ) from None
    first, last = (_date(noted.get(key)) if isinstance(noted, dict) else None for key in ("from", "to"))
    if first is None or last is None or first > last:
        raise CostError("cost/coverage.json holds no `from` and `to` days")
    return first, last


def _by_job(folder: Path, jobs: set[str]) -> tuple[dict[str, dict[date, dict[str, int]]], set[str]]:
    """Job -> day -> tokens, uncached and fires, from the scheduled lines of the runs file; and the
    names of every job the runs file holds a scheduled line of."""
    path = folder / "cost" / "runs.jsonl"
    if not path.is_file():
        raise CostError(
            f"no cost/runs.jsonl in --dir (run {receipt.COST_CMD} (your own folder if it differs))"
        )
    try:
        rows = receipt._rows(path)
    except (OSError, UnicodeDecodeError):
        raise CostError("cost/runs.jsonl cannot be read") from None
    sums: dict[str, dict[date, list[Any]]] = {job: {} for job in jobs}
    held: set[str] = set()
    for row in rows:
        job, day = row.get("job"), _date(row.get("day"))
        if row.get("class") == "scheduled" and isinstance(job, str) and job.strip():
            held.add(job.strip())
        if row.get("class") != "scheduled" or not isinstance(job, str) or job.strip() not in jobs or not day:
            continue
        usage = row["usage"] if isinstance(row.get("usage"), dict) else {}
        count = {key: int(receipt._number(usage.get(key)) or 0) for key in COUNTS}
        line = sums[job.strip()].setdefault(day, [0, 0, set(), 0])
        line[0] += sum(count.values())
        line[1] += sum(count.values()) - count["cache_read"]
        if isinstance(row.get("session"), str):
            line[2].add(row["session"])
        else:
            line[3] += 1  # a line without a run's mark is one fire
    return {
        job: {day: {"tokens": t, "uncached": u, "fires": len(m) + n} for day, (t, u, m, n) in days.items()}
        for job, days in sums.items()
    }, held


def _spread(values: list[int]) -> dict[str, float]:
    return {"least": min(values), "median": statistics.median(values), "most": max(values)}


def _before_span(
    days: dict[date, Any], covered: tuple[date, date], first: date, before_days: int
) -> list[date]:
    """A job's before days for a change on `first`: from the latest of the record's first day,
    `before_days` days back and the job's first day in the record, to the day before the change (not
    past the record's last day). `saved` and `saved note` both count by this."""
    lo, hi = covered
    # A job's before days start at its first day in the record: the days before it first ran are not
    # days it ran 0 times (it did not exist yet), so they would read as a saving the wrong way.
    start = max(lo, first - timedelta(days=before_days), min(days, default=lo))
    return _span(start, min(hi, first - timedelta(days=1)))


def _job(
    changes: list[dict[str, Any]],
    days: dict[date, dict[str, int]],
    covered: tuple[date, date],
    until: date,
    before_days: int,
) -> dict[str, Any]:
    """One job's before days, change days and after days, with the saving of each after day."""
    zero = {"tokens": 0, "uncached": 0, "fires": 0}
    first, (lo, hi) = changes[0]["day"], covered
    changed = {c["day"] for c in changes}
    before = _before_span(days, covered, first, before_days)
    known = len(before) >= MIN_BEFORE
    out: dict[str, Any] = {
        "changes": [
            {"n": n, "day": c["day"].isoformat(), "what": c["what"], "from": c["from"], "note": c["note"]}
            for n, c in enumerate(changes, start=1)
        ],
        "in_record": bool(days),
        "known": known,
        "before": {"days": len(before)},
        "change_days": [
            {"day": d.isoformat(), "changes": [n for n, c in enumerate(changes, 1) if c["day"] == d]}
            | (days.get(d, zero) if lo <= d <= hi else {"in_record": False})
            for d in sorted(changed)
        ],
    }
    if known:
        tokens = [days.get(d, zero)["tokens"] for d in before]
        out["before"] |= {"from": before[0].isoformat(), "to": before[-1].isoformat()}
        out["before"] |= {
            "tokens": _spread(tokens),
            "fires": _spread([days.get(d, zero)["fires"] for d in before]),
        }
        out["before"]["uncached_median"] = statistics.median(days.get(d, zero)["uncached"] for d in before)
    after = []
    for d in _span(first + timedelta(days=1), min(hi, until)):
        if d in changed:
            continue
        in_force = [(n, c) for n, c in enumerate(changes, start=1) if c["day"] < d]
        froms = {c["from"] for _n, c in in_force}
        line = {"day": d.isoformat(), "changes": [n for n, _c in in_force], **days.get(d, zero)}
        line["from"] = froms.pop() if len(froms) == 1 else "both"
        if known:
            line["saved"] = out["before"]["tokens"]["median"] - line["tokens"]
            line["saved_uncached"] = out["before"]["uncached_median"] - line["uncached"]
            line["below_every_before_day"] = line["tokens"] < out["before"]["tokens"]["least"]
        after.append(line)
    out["after_days"] = after
    out["after"] = {key: sum(line[key] for line in after) for key in ("tokens", "uncached", "fires")}
    out["after"]["days"] = len(after)
    if known:
        out["after"] |= {key: sum(line[key] for line in after) for key in ("saved", "saved_uncached")}
        out["after"]["below_every_before_day"] = sum(line["below_every_before_day"] for line in after)
    # The token page's forecast (on the first change, when it carries a number) beside what was measured.
    forecast = _forecast_a_day(changes[0])
    comparable = forecast is not None and known and len(after) >= MIN_AFTER
    out["forecast_tokens_a_day"] = forecast
    out["forecast_recorded"] = changes[0].get("forecast") is not None
    out["days_after"] = len(after)
    out["measured_median_a_day"] = statistics.median(line["saved"] for line in after) if comparable else None
    out["days_below"] = out["after"]["below_every_before_day"] if comparable else None
    return out


def _window(day: str) -> tuple[float, float]:
    start = datetime.combine(date.fromisoformat(day), datetime.min.time())
    return start.timestamp(), (start + timedelta(days=1)).timestamp()


def _not_known(why: str) -> dict[str, Any]:
    return {"known": False, "why": why, "tokens": None}


def _review_use(folder: Path, days: list[str]) -> dict[str, Any]:
    """The nightly review's tokens on these days, as the receipt reads them."""
    if not (folder / "usage.jsonl").is_file():
        return _not_known("no usage.jsonl in --dir")
    total = 0
    try:
        for day in days:
            used = receipt._usage(folder, *_window(day))
            total += used["input"] + used["output"]
    except (OSError, UnicodeDecodeError):
        return _not_known("usage.jsonl cannot be read")
    return {"known": True, "tokens": total}


def _check_use(path: Path | None, days: list[str]) -> dict[str, Any]:
    """The check's asks and prompt characters on these days, from its log; tokens from characters."""
    if path is None:
        return _not_known("give --check-log FILE")
    if not path.is_file():
        return _not_known("the check's log is not there")
    asks = chars = 0
    try:
        for day in days:
            seen = receipt._check(path, *_window(day)) or {}
            asks += seen.get("asked", 0)
            chars += seen.get("chars", 0)
    except (OSError, UnicodeDecodeError):
        return _not_known("the check's log cannot be read")
    return {"known": True, "asks": asks, "chars": chars, "tokens": round(chars / receipt.CHARS_PER_TOKEN)}


def _model_calls(folder: Path, days: list[str]) -> int:
    """The agent's model calls on these days: `calls` over the cost record's lines of those days whose
    class does not start with "auxiliary" (a line without `calls` is one call)."""
    wanted, calls = set(days), 0
    for row in receipt._rows(folder / "cost" / "runs.jsonl"):
        kind = row.get("class")
        if row.get("day") not in wanted or (isinstance(kind, str) and kind.startswith("auxiliary")):
            continue
        number = receipt._number(row.get("calls"))
        calls += int(number) if number is not None else 1
    return calls


def _session_calls(folder: Path, days: list[str]) -> dict[str, int]:
    """Session mark -> its model calls on these days, from the cost record's lines whose class does not
    start with "auxiliary" (a line without `calls` is one call). The mark is the one the start log and
    the token page use (`cost._key` of the session's id)."""
    wanted: set[str] = set(days)
    calls: dict[str, int] = collections.Counter()
    for row in receipt._rows(folder / "cost" / "runs.jsonl"):
        kind, mark = row.get("class"), row.get("session")
        if row.get("day") not in wanted or (isinstance(kind, str) and kind.startswith("auxiliary")):
            continue
        if not isinstance(mark, str):
            continue
        number = receipt._number(row.get("calls"))
        calls[mark] += int(number) if number is not None else 1
    return calls


NO_RECORD = "no cost record for these days yet: run `cost` first"


def _has_record(folder: Path, days: list[str]) -> bool:
    """Whether the cost record holds a line of these days whose class does not start with
    "auxiliary". Without one, the agent's calls on these days are not known (never a known 0)."""
    wanted = set(days)
    for row in receipt._rows(folder / "cost" / "runs.jsonl"):
        kind = row.get("class")
        if row.get("day") in wanted and not (isinstance(kind, str) and kind.startswith("auxiliary")):
            return True
    return False


def _placed_per_session(folder: Path, marks: dict[str, int], days: list[str]) -> dict[str, Any]:
    """The token page's rule: the characters placed in each session (the start log) over
    `CHARS_PER_TOKEN`, times that session's model calls on these days. A session the start log holds no
    `placed`/`kept_last_block` row of (held out, a skipped platform, or no row) adds nothing."""
    try:
        if not _has_record(folder, days):
            return _not_known(NO_RECORD)
        calls = _session_calls(folder, days)
    except (OSError, UnicodeDecodeError):
        return _not_known("cost/runs.jsonl cannot be read")
    hit = [(size, calls[mark]) for mark, size in marks.items() if calls.get(mark)]
    return {
        "known": True,
        "rule": "per_session",
        "upper_bound": False,
        "sessions": len(hit),
        "chars": sum(size for size, _n in hit),
        "calls": sum(n for _s, n in hit),
        "tokens": round(sum(size * n for size, n in hit) / receipt.CHARS_PER_TOKEN),
    }


def _placed_use(
    folder: Path, path: Path | None, sections: int, days: list[str], starts: Path | None = None
) -> dict[str, Any]:
    """The tokens of the lessons placed in the agent's prompt on these days. With a readable start log
    (`starts.jsonl` beside the check's log): per session, as the token page counts them. Without one: at
    most the block(s) built from the lesson file as it is today, over `CHARS_PER_TOKEN`, once for each
    of the agent's model calls."""
    if starts is not None:
        from . import where_read as rd

        marks = rd.placed(starts)
        if marks is not None:
            return _placed_per_session(folder, marks, days)
    if path is None:
        return _not_known("give --lessons-file FILE")
    try:
        from satis_lesson_check import core
    except ImportError:
        return _not_known("the `satis_lesson_check` folder is not beside `satis_counter`")
    try:
        blocks, _counts = core.place_blocks(path, sections=sections)
    except (core.PlaceFault, OSError, UnicodeDecodeError, ValueError):
        return _not_known("the lesson file cannot be read")
    chars = sum(len(block) for block in blocks)
    try:
        if not _has_record(folder, days):
            return _not_known(NO_RECORD)
        calls = _model_calls(folder, days)
    except (OSError, UnicodeDecodeError):
        return _not_known("cost/runs.jsonl cannot be read")
    per_call = chars / receipt.CHARS_PER_TOKEN
    return {
        "known": True,
        "upper_bound": True,
        "sections": sections,
        "chars": chars,
        "calls": calls,
        "tokens": round(per_call * calls),
    }


def _own_use(
    folder: Path,
    days: list[str],
    *,
    check_log: Path | None = None,
    lessons_file: Path | None = None,
    place_sections: int = 1,
) -> dict[str, Any]:
    """Each part of the add-on's own use on these days, `known` or not, and the sum of the known ones."""
    parts = {
        "review": _review_use(folder, days),
        "check": _check_use(check_log, days),
        "placed": _placed_use(
            folder,
            lessons_file,
            place_sections,
            days,
            check_log.parent / STARTS_LOG if check_log is not None else None,
        ),
    }
    return {
        "days": len(days),
        "parts": parts,
        "known_tokens": sum(part["tokens"] for part in parts.values() if part["known"]),
        "left_out": [key for key, part in parts.items() if not part["known"]],
    }


def gather(
    folder: Path,
    *,
    changes_file: Path | None = None,
    before_days: int = BEFORE_DAYS,
    until: date | None = None,
    check_log: Path | None = None,
    lessons_file: Path | None = None,
    place_sections: int = 1,
) -> dict[str, Any]:
    """Everything the page says, as numbers and days. Raises `CostError` when an input cannot be read."""
    folder = Path(folder).expanduser()
    if not folder.is_dir():
        raise CostError("no such folder (give the counter's --dir)")
    if before_days < MIN_BEFORE:
        raise CostError(f"--before-days is {MIN_BEFORE} or more")
    if place_sections not in (1, 2):
        raise CostError("--place-sections is 1 or 2")
    changes = read_changes(changes_file or folder / "changes.jsonl")
    covered = _coverage(folder)
    # The record's last day is the day the nightly count ran: a part of a day, which would read as
    # a saving. Without --until the page stops the day before it.
    until = until or max(covered[0], covered[1] - timedelta(days=1))
    names: list[str] = []
    for change in sorted(changes, key=lambda c: (c["day"], c["line"])):
        if change["job"] not in names:
            names.append(change["job"])
    record, held = _by_job(folder, set(names))
    jobs = []
    for i, name in enumerate(names, start=1):
        own = sorted((c for c in changes if c["job"] == name), key=lambda c: (c["day"], c["line"]))
        job = {"label": f"j{i}", "name": name} | _job(own, record[name], covered, until, before_days)
        if any(c["shared_name"] for c in own):  # `saved note` warned: more than one job has this name
            job["shared_name"] = True
        if not job["in_record"]:  # not in the cost record: listed, and in no sum
            job |= {"known": False, "after_days": [], "measured_median_a_day": None, "days_below": None}
        jobs.append(job)
    by_day: dict[str, dict[str, dict[str, float]]] = {}
    for job in jobs:
        for line in job["after_days"] if job["known"] else []:
            sums = by_day.setdefault(line["day"], {h: {"tokens": 0, "uncached": 0} for h in HEADINGS})
            sums[line["from"]]["tokens"] += line["saved"]
            sums[line["from"]]["uncached"] += line["saved_uncached"]
    by_day = dict(sorted(by_day.items()))
    total = {
        h: {k: sum(day[h][k] for day in by_day.values()) for k in ("tokens", "uncached")} for h in HEADINGS
    }
    satis_days = sorted(
        {line["day"] for j in jobs if j["known"] for line in j["after_days"] if line["from"] == "satis"}
    )
    own = _own_use(
        folder, satis_days, check_log=check_log, lessons_file=lessons_file, place_sections=place_sections
    )
    return {
        "method": "saved-v1",
        "what_this_is": "a before/after count on one agent, not an experiment",
        "covers": {"from": covered[0].isoformat(), "to": covered[1].isoformat()},
        "until": until.isoformat(),
        "before_days": before_days,
        "jobs": jobs,
        # Names, printed only with --with-text: the jobs the record does hold, for a job not in it.
        "record_jobs": sorted(held)[:RECORD_JOBS_SHOWN] if not all(j["in_record"] for j in jobs) else [],
        "record_jobs_held": len(held),
        "saved_by_day": by_day,
        "saved": total,
        "own_use": own,
        "net_satis": total["satis"]["tokens"] - own["known_tokens"],
        "closing": list(CLOSING),
    }


def _n(value: float) -> str:
    return f"{value:,.0f}" if value == int(value) else f"{value:,.1f}"


def _fires(n: int) -> str:
    return f"{n:,} fire{'' if n == 1 else 's'}"


WHO = {"satis": "proposed by a Satis page", "elsewhere": "not from Satis"}


def _job_lines(
    job: dict[str, Any],
    *,
    with_text: bool,
    until: str,
    covers_to: str,
    held: list[str] | None = None,
    count: int = 0,
) -> list[str]:
    name = job["name"] if with_text else job["label"]
    lines = [f"{name}: {len(job['changes'])} change{'' if len(job['changes']) == 1 else 's'}"]
    if job.get("shared_name"):
        lines[0] += " (the name of more than one job: counted together)"
    for c in job["changes"]:
        note = f" ({c['note']})" if with_text and c["note"] else ""
        lines.append(f"  {c['n']}) {c['day']} {c['what']}, {WHO[c['from']]}{note}")
    if not job["in_record"]:
        said = "  not in the cost record: it holds no scheduled run of this job by this name; in no sum."
        if with_text and held:
            more = f" (the first {len(held)} by name, of {count})" if count > len(held) else ""
            said += f" The jobs it holds{more}: {', '.join(held)}."
        elif with_text:
            said += " It holds no scheduled job."
        return [*lines, said]
    for d in job["change_days"]:
        made = f"  {d['day']}: change {', '.join(map(str, d['changes']))} made; in neither window"
        lines.append(
            made
            + (
                f" ({d['tokens']:,} tokens, {_fires(d['fires'])})"
                if "tokens" in d
                else " (not in the record)"
            )
        )
    after, before = job["after"], job["before"]
    after_days = f"{after['days']} day{'' if after['days'] == 1 else 's'}"
    before_days = f"{before['days']} day{'' if before['days'] == 1 else 's'}"
    if not job["known"]:
        lines.append(
            f"  too few days before: the record holds {before_days} of this job before the change "
            f"({MIN_BEFORE} needed); in no sum."
        )
        if after["days"]:
            lines.append(
                f"  after: {after_days}, {_fires(after['fires'])}, {after['tokens']:,} tokens "
                "(no saving reckoned)"
            )
        return lines
    t, f = before["tokens"], before["fires"]
    lines += [
        f"  before: {before_days}, {before['from']} to {before['to']}",
        f"    tokens a day: median {_n(t['median'])}, least {t['least']:,}, most {t['most']:,} "
        f"(uncached median {_n(before['uncached_median'])})",
        f"    fires a day: median {_n(f['median'])}, least {f['least']:,}, most {f['most']:,}",
    ]
    if not after["days"]:
        lines.append(f"  after: no day yet (the record covers to {covers_to}, the page counts to {until})")
        return lines
    lines.append("  after, a day [changes in force]: fires, tokens, saved = the before median less the day")
    for d in job["after_days"]:
        flag = ", below every before day" if d["below_every_before_day"] else ""
        lines.append(
            f"    {d['day']} [{'+'.join(map(str, d['changes']))}]: {_fires(d['fires'])}, "
            f"{d['tokens']:,} tokens, saved {_n(d['saved'])} (uncached {_n(d['saved_uncached'])}){flag}"
        )
    lines += [
        f"  after: {after_days}, {_fires(after['fires'])}, {after['tokens']:,} tokens; "
        f"saved {_n(after['saved'])} tokens (uncached {_n(after['saved_uncached'])})",
        f"  days below every before day: {after['below_every_before_day']} of {after['days']}",
    ]
    return lines


def _forecast_lines(job: dict[str, Any]) -> list[str]:
    """The token page's forecast beside what was measured: two numbers side by side, no verdict."""
    forecast = job.get("forecast_tokens_a_day")
    if forecast is None:
        return [] if job.get("forecast_recorded", True) else ["  forecast: none recorded"]
    said = f"  the page forecast {_n(forecast)} a day; "
    days = job["days_after"]
    if days < MIN_AFTER:
        return [said + "too few days after to compare"]
    if job["measured_median_a_day"] is None:
        return [said + "measured: not known (too few days before the change)"]
    return [
        said + f"measured: median {_n(job['measured_median_a_day'])} a day over {days} days after "
        f"({job['days_below']} of {days} below every day before)"
    ]


def describe(found: dict[str, Any], *, with_text: bool = False) -> str:
    lines = [
        "What a change to a scheduled job saved: a before/after count on one agent, not an experiment",
        f"From the agent's own cost record, {found['covers']['from']} to {found['covers']['to']}; "
        f"after days up to {found['until']}. Tokens.",
        "THIS PAGE NAMES YOUR JOBS (--with-text)."
        if with_text
        else "Counts and dates only: jobs are j1, j2, ... by their first change (names with --with-text).",
        "Tokens: input, cache write, cache read and output together; uncached: without the cache reads.",
    ]
    for job in found["jobs"]:
        lines += [
            "",
            *_job_lines(
                job,
                with_text=with_text,
                until=found["until"],
                covers_to=found["covers"]["to"],
                held=found.get("record_jobs"),
                count=found.get("record_jobs_held", 0),
            ),
            *_forecast_lines(job),
        ]
    lines += [
        "",
        "Saved, tokens a day, by where the changes in force came from (both: some from Satis, some not)",
    ]
    if not found["saved_by_day"]:
        lines.append("  no day to count: no job has 3 before days and a day after its change")
    else:
        lines.append(f"  {'day':<14}" + "".join(f"{h:>14}" for h in HEADINGS))
        for day, sums in found["saved_by_day"].items():
            lines.append(f"  {day:<14}" + "".join(f"{_n(sums[h]['tokens']):>14}" for h in HEADINGS))
        for key, word in (("tokens", "all"), ("uncached", "all, uncached")):
            lines.append(f"  {word:<14}" + "".join(f"{_n(found['saved'][h][key]):>14}" for h in HEADINGS))
    lines += ["", *_own_lines(found)]
    return "\n".join([*lines, "", *CLOSING])


def _own_lines(found: dict[str, Any]) -> list[str]:
    """The add-on's own use, part by part, and the net line (never left out)."""
    own, satis = found["own_use"], found["saved"]["satis"]["tokens"]
    parts = own["parts"]
    lines = [f"What the add-on itself used on the {own['days']} days credited to satis:"]
    review, check, placed = parts["review"], parts["check"], parts["placed"]
    if review["known"]:
        lines.append(f"  the nightly review: {review['tokens']:,} tokens (its model calls, from usage.jsonl)")
    else:
        lines.append(f"  the nightly review: not known ({review['why']})")
    if check["known"]:
        lines.append(
            f"  the check: {check['asks']:,} ask{'' if check['asks'] == 1 else 's'}, "
            f"about {check['tokens']:,} tokens (from characters)"
        )
    else:
        lines.append(f"  the check: not known ({check['why']})")
    if placed["known"] and placed.get("rule") == "per_session":
        lines += [
            f"  the placed lessons: about {placed['tokens']:,} tokens ({placed['calls']:,} model calls of "
            f"{placed['sessions']:,} sessions given lessons)",
            "    an estimate: characters placed in each session (the start log) / "
            f"{receipt.CHARS_PER_TOKEN} = tokens,",
            "    times that session's model calls; a session given no lessons counts nothing.",
        ]
    elif placed["known"]:
        lines += [
            f"  the placed lessons: at most {placed['tokens']:,} tokens ({placed['chars']:,} characters "
            f"placed, {placed['calls']:,} model calls of the agent)",
            "    an upper bound: the lesson file as it is today, in every call; after a session's first",
            "    call the block is mostly read from the cache.",
            "    no start log: counted as if every session had the lessons",
        ]
    else:
        lines.append(f"  the placed lessons: not known ({placed['why']})")
    lines += NOT_COUNTED
    used = f"Net for satis: {_n(satis)} saved less {own['known_tokens']:,} used"
    if not own["left_out"]:
        lines.append(f"{used} = {_n(found['net_satis'])} tokens, over the same {own['days']} days.")
    else:
        names = ", ".join(word for key, word in PARTS if key in own["left_out"])
        lines += [
            f"{used} by the parts known = {_n(found['net_satis'])} tokens, over the same {own['days']} days;",
            f"  left out, not known: {names}.",
        ]
    return lines


def _days_lines(found: dict[str, Any]) -> list[dict[str, Any]]:
    """The lines of `saved/days.jsonl`: one per job and day after a change (the job by its name)."""
    out = []
    for job in found["jobs"]:
        before = job["before"]
        for d in job["after_days"]:
            out.append(
                {
                    "method": "saved-days-v1",
                    "job": job["name"],
                    "known": job["known"],
                    "before_days": before["days"],
                }
                | {"before_median": before["tokens"]["median"] if job["known"] else None}
                | {"before_median_uncached": before.get("uncached_median")}
                | {"what": [job["changes"][n - 1]["what"] for n in d["changes"]]}
                | {key: d.get(key) for key in ("day", "changes", "from", "fires", "tokens", "uncached")}
                | {key: d.get(key) for key in ("saved", "saved_uncached", "below_every_before_day")}
            )
    return out


def write(folder: Path, found: dict[str, Any]) -> int:
    out = cost.own_folder(folder) / "saved"
    os.makedirs(out, mode=0o700, exist_ok=True)
    os.chmod(out, 0o700)
    rows = _days_lines(found)
    tmp = out / "days.jsonl.tmp"
    tmp.write_text("".join(json.dumps(row, sort_keys=True) + "\n" for row in rows), encoding="utf-8")
    os.chmod(tmp, 0o600)
    os.replace(tmp, out / "days.jsonl")
    return len(rows)


# --- `saved note`: record a change by the short id the token page printed ------------------------------

OTHER_AGENT = "this folder counts another agent or another profile; give each a folder of its own"
SEVERAL_PROFILES = (
    "more than one profile of --home ran a job of that name; bring the record up to date with "
    f"{receipt.COST_CMD} for the profile you changed, then run `saved` without --home"
)


def _marks_of(db: Path) -> set[str]:
    """The marks (as the cost record writes them) of every session in a profile's database."""
    from . import where_read as rd

    try:
        con = rd.open_ro(db)
        try:
            return {
                cost._key(row[0]) for row in con.execute("SELECT id FROM sessions") if isinstance(row[0], str)
            }
        finally:
            con.close()
    except (OSError, sqlite3.Error):
        raise CostError("the agent's database cannot be read") from None


def _record_marks(folder: Path) -> set[str] | None:
    """The session marks of the cost record in --dir: None when there is no record; refuses a record
    the other reader wrote."""
    out = folder / "cost"
    if not (out / "runs.jsonl").is_file():
        return None
    with contextlib.suppress(OSError, ValueError):
        noted = json.loads((out / "coverage.json").read_text(encoding="utf-8"))
        if isinstance(noted, dict) and noted.get("method") not in (None, "hermes-runs-v1"):
            raise CostError(OTHER_AGENT)
    try:
        rows = receipt._rows(out / "runs.jsonl")
    except (OSError, UnicodeDecodeError):
        raise CostError("cost/runs.jsonl cannot be read") from None
    return {row["session"] for row in rows if isinstance(row.get("session"), str)}


def update_cost(folder: Path, db: Path) -> None:
    """Bring the cost record in --dir up to date from one profile's database: what
    `python3.12 -m satis_counter.cost --dir DIR --state-db DB` does, as a function and without its line.

    The record does not say which database it was made from. Its lines carry each session's mark, so a
    record none of whose marked lines is a session of this database is another agent's: refused. A
    record whose lines carry no mark (an earlier version) cannot be told apart and is brought up to date."""
    folder = Path(folder).expanduser()
    marks = _record_marks(folder)
    if marks and not marks & _marks_of(db):
        raise CostError(OTHER_AGENT)
    said, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(said), contextlib.redirect_stderr(err):
        code = cost.main(["--dir", str(folder), "--state-db", str(db)])
    if code != 0:
        why = err.getvalue().strip().splitlines()
        why_text = why[-1].removeprefix("satis_counter.cost: ") if why else "the cost command failed"
        raise CostError(f"the cost record cannot be brought up to date: {why_text}")


#: One job id in several profiles (a cloned profile keeps its jobs' ids). The token page reads a
#: profile under `profiles/` as a home of its own when --home is that folder, so the note finds the
#: job there once; the home's own profile has no such route.
ONE_ID_SEVERAL_PROFILES = (
    "the id is a job of {n} profiles of this home; for a profile under profiles/, give --home that "
    "profile's own folder"
)


class NoteError(CostError):
    """The note cannot be written; the message names no job, profile or path."""


def _home_args(home: Path) -> argparse.Namespace:
    from . import where

    return where.parser().parse_args(["--home", str(home)])


def _find_job(home: Path, short_id: str) -> tuple[dict[str, Any], str, Any, Any]:
    """The profile and the full id of the one job whose id starts with `short_id`, the page's window
    and its built page (to read its cuts). Looked up as the token page reads the home."""
    from . import where

    if len(short_id) < 8:
        raise NoteError("--job takes the short id the token page prints (8 characters) or more of the id")
    args = _home_args(home)
    try:
        w = where.window(args)
        profiles, w["twice"] = where.read(args, w["start_ts"], w["end_ts"])
        w["board"] = where.read_boards(args, profiles, w["start_ts"], w["end_ts"])
    except where.WhereError as error:
        raise NoteError(str(error)) from None
    page = where.Page(profiles, args, w)
    hits: dict[tuple[int, str], dict[str, Any]] = {}
    for p in page.found.read:
        for job_id in {j["id"] for j in page.found.jobs if j["profile"] is p} | set(p["jobs"] or {}):
            if job_id.startswith(short_id):
                hits[(id(p), job_id)] = p
    if not hits:
        raise NoteError("no job of this home has that id")
    if len(hits) > 1 and len({job_id for _pid, job_id in hits}) == 1:
        raise NoteError(ONE_ID_SEVERAL_PROFILES.format(n=len(hits)))
    if len(hits) > 1:
        raise NoteError(f"{len(hits)} jobs of this home have ids that start so; give more of the id")
    ((_pid, job_id), p), = hits.items()  # fmt: skip
    return p, job_id, page, w


def _forecast(page: Any, w: dict[str, Any], p: dict[str, Any], job_id: str) -> dict[str, Any] | None:
    """What the token page states for the job when it is one of its cuts, else None."""
    from . import where

    page.lines()  # fills the jobs named under the refusals, as the page does
    items = where.cut_items(page.found, frozenset(page.named))[: where.CUTS]
    for item in items:
        j = item["job"]
        if j["id"] != job_id or j["profile"] is not p:
            continue
        out: dict[str, Any] = {"tokens_a_day": None, "kind": item["kind"], "window_days": where.CUT_DAYS}
        if item["saves_a_day"] is None:
            takes = item["takes_a_day"]
            return out | {"basis": "trade", "takes_a_day": None if takes is None else round(takes)}
        if where.daily(j, w):
            return out | {"tokens_a_day": round(item["saves_a_day"]), "basis": "a_day"}
        days = where.recent(w)[2]
        a_run = item["saves_a_day"] * days / item["said_nothing"] if item["said_nothing"] else None
        return out | {"basis": "a_run", "tokens_a_run": None if a_run is None else round(a_run)}
    return None


def _job_name(folder: Path, p: dict[str, Any], job_id: str) -> tuple[str, bool]:
    """The job's name exactly as the cost record's lines have it: the lines of its sessions; and whether
    another job id's sessions carry the same name in the record (`saved` counts a job by its name)."""
    marks = {cost._key(sid) for sid, job in p["job_of"].items() if job == job_id}
    others = {cost._key(sid) for sid, job in p["job_of"].items() if job != job_id}
    names: collections.Counter[str] = collections.Counter()
    elsewhere: set[str] = set()
    for row in receipt._rows(folder / "cost" / "runs.jsonl"):
        if row.get("class") == "scheduled" and isinstance(row.get("job"), str):
            if row.get("session") in marks:
                names[row["job"].strip()] += 1
            elif row.get("session") in others:
                elsewhere.add(row["job"].strip())
    if not names:
        raise NoteError("the cost record holds no run of this job: there is nothing to count it by")
    name = names.most_common(1)[0][0]
    return name, name in elsewhere


def _days_before(folder: Path, name: str, day: date) -> int:
    """The before days `saved` will count for job `name` changed on `day`; 0 when the record holds no
    line of the job."""
    days = _by_job(folder, {name})[0][name]
    if not days:
        return 0
    return len(_before_span(days, _coverage(folder), day, BEFORE_DAYS))


def week_command(folder: Path, home: Path) -> str:
    """The page, as it works from any folder on this machine: this Python by its full path and the
    folder that holds the package on the path."""
    package = Path(__file__).resolve().parent.parent
    return (
        f"PYTHONPATH={shlex.quote(str(package))} {shlex.quote(sys.executable or 'python3')} "
        f"-m satis_counter.saved --dir {shlex.quote(str(folder))} --home {shlex.quote(str(home))}"
    )


def note(
    home: Path, folder: Path, short_id: str, what: str, *, came_from: str | None = None,
    day: date | None = None, text: str | None = None,
) -> tuple[dict[str, Any], list[str]]:  # fmt: skip
    """Record one change: bring the cost record up to date, read the token page's cuts, append the
    line to `<dir>/changes.jsonl`. Returns the line and what to print (at most 6 lines)."""
    home, folder = Path(home).expanduser(), Path(folder).expanduser()
    if what not in WHATS:
        raise NoteError(f"--what is one of {', '.join(WHATS)}")
    if not home.is_dir():
        raise NoteError("--home is not a folder")
    p, job_id, page, w = _find_job(home, short_id)
    cost.own_folder(folder)
    update_cost(folder, p["db"])
    name, shared = _job_name(folder, p, job_id)
    forecast = _forecast(page, w, p, job_id)
    day = day or date.today()
    line: dict[str, Any] = {"day": day.isoformat(), "job": name, "what": what}
    line["from"] = came_from or ("satis" if forecast is not None else "elsewhere")
    if text is not None:
        line["note"] = text
    if forecast is not None:
        line["forecast"] = forecast
    if shared:
        line["shared_name"] = True
    path = folder / "changes.jsonl"
    fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    with os.fdopen(fd, "a", encoding="utf-8") as changes:
        changes.write(json.dumps(line, sort_keys=True) + "\n")
    said = [f"Recorded in changes.jsonl: job {job_id[:8]}, {what}, from {line['from']}, {day.isoformat()}."]
    if forecast is not None:
        if forecast["basis"] == "a_day":
            said.append(f"The page forecast: saves {_n(forecast['tokens_a_day'])} tokens a day.")
        elif forecast["basis"] == "a_run" and forecast["tokens_a_run"] is not None:
            said.append(f"The page forecast: saves about {_n(forecast['tokens_a_run'])} tokens a run.")
        elif forecast["basis"] == "trade":
            said.append("The page called this job a trade, not a saving: no forecast.")
    before = _days_before(folder, name, day)
    days = f"{before} day{'' if before == 1 else 's'}"
    said.append(f"The cost record holds {days} of this job before the change.")
    if before < MIN_BEFORE:
        said.append("Too few days before the change to count a saving; the page will say not known.")
    if shared:
        said.append("Another job has the same name; `saved` will count both together.")
    said.append(f"In a week: {week_command(folder, home)}")
    return line, said


def note_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="satis_counter.saved note",
        description="Record a change to a scheduled job by the short id the token page printed.",
    )
    p.add_argument("--home", required=True, help="the Hermes home the token page read")
    p.add_argument("--dir", required=True, help="the counter's folder; changes.jsonl is written in it")
    p.add_argument("--job", required=True, help="the job's short id as the token page prints it (or more)")
    p.add_argument("--what", required=True, choices=WHATS, help="what was changed")
    p.add_argument(
        "--from", dest="came_from", choices=FROMS,
        help="whether a Satis page proposed it (default: satis when the job is one of the page's cuts)",
    )  # fmt: skip
    p.add_argument("--day", help="the day of the change, YYYY-MM-DD (default: today)")
    p.add_argument("--note", help="your words, kept in the line (printed only with --with-text)")
    p.add_argument(
        "--reader", choices=("hermes", "claude-code"), default="hermes",
        help="whose record (the note is for a Hermes home only)",
    )  # fmt: skip
    return p


def note_main(argv: list[str]) -> int:
    first = argparse.ArgumentParser(add_help=False)
    first.add_argument("--reader")
    if first.parse_known_args(argv)[0].reader == "claude-code":
        print(
            "satis_counter.saved: note is for a Hermes home only, not for --reader claude-code",
            file=sys.stderr,
        )
        return 2
    args = note_parser().parse_args(argv)
    try:
        day = _date(args.day) if args.day is not None else None
        if args.day is not None and day is None:
            raise NoteError("--day is a date like 2026-12-14")
        _line, said = note(
            Path(args.home), Path(args.dir), args.job.strip(), args.what,
            came_from=args.came_from, day=day, text=args.note,
        )  # fmt: skip
    except CostError as error:
        print(f"satis_counter.saved: {error}", file=sys.stderr)
        return 2
    except OSError as error:
        print(
            f"satis_counter.saved: changes.jsonl cannot be written ({type(error).__name__})", file=sys.stderr
        )
        return 2
    print("\n".join(said))
    return 0


def _changed_profiles(home: Path, names: set[str]) -> list[Path]:
    """The databases of the home's profiles that ran a changed job (by the name the cost record gives)."""
    args = _home_args(home)
    from . import where

    try:
        w = where.window(args)
        profiles, _twice = where.read(args, w["start_ts"], w["end_ts"])
    except where.WhereError as error:
        raise CostError(str(error)) from None
    from . import where_read as rd

    dbs = []
    for p in profiles:
        if p["problem"] is not None:
            continue
        try:
            con = rd.open_ro(p["db"])
            try:
                titles = con.execute("SELECT title FROM sessions WHERE source = 'cron'").fetchall()
            finally:
                con.close()
        except (OSError, sqlite3.Error):
            continue
        ran = {
            (t or "").split(" · ")[0].strip() or "(no name)"
            for (t,) in titles
            if t is None or isinstance(t, str)
        }
        if ran & names:
            dbs.append(p["db"])
    return dbs


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="satis_counter.saved", description=(__doc__ or "").split("\n\n")[0])
    p.add_argument(
        "--home",
        help="a Hermes home: first bring the cost record up to date from the profile of the changed jobs",
    )
    p.add_argument(
        "--dir", required=True, help="the counter's folder; reads cost/runs.jsonl and coverage.json"
    )
    p.add_argument(
        "--changes", help="your changes file, one JSON object a line (default: changes.jsonl in --dir)"
    )
    p.add_argument(
        "--before-days", type=int, default=BEFORE_DAYS, help="covered days before a job's first change (14)"
    )
    p.add_argument(
        "--until",
        help="the last day counted, YYYY-MM-DD (default: the day before the record's last day, "
        "which is a part of a day)",
    )
    p.add_argument("--check-log", help="the check's log file (its `log_file` setting), for its asks")
    p.add_argument("--lessons-file", help="your lesson file, for the lessons placed in the agent's prompt")
    p.add_argument(
        "--place-sections", type=int, default=1, help="sections the add-on places (its `place_sections`, 1)"
    )
    p.add_argument("--with-text", action="store_true", help="print the jobs' names and your notes")
    p.add_argument("--json", action="store_true", help="the same facts as one JSON object")
    p.add_argument("--write", action="store_true", help="also write saved/days.jsonl in --dir (yours only)")
    return p


def bring_up_to_date(home: Path, folder: Path, changes_file: Path | None) -> None:
    """`--home`: the cost record in --dir brought up to date from the profile of the changed jobs."""
    names = {c["job"] for c in read_changes(changes_file or folder / "changes.jsonl")}
    dbs = _changed_profiles(home, names)
    if len(dbs) > 1:
        # several profiles ran a job of that name: the one whose sessions the record already counts
        marks = _record_marks(folder)
        dbs = [db for db in dbs if marks and marks & _marks_of(db)]
        if len(dbs) != 1:
            raise CostError(SEVERAL_PROFILES)
    if not dbs:
        raise CostError("no profile of --home ran a changed job; the cost record was not brought up to date")
    update_cost(folder, dbs[0])


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["note"]:
        return note_main(argv[1:])
    args = parser().parse_args(argv)
    try:
        until = _date(args.until) if args.until is not None else None
        if args.until is not None and until is None:
            raise CostError("--until is a date like 2026-12-14")
        if args.home is not None:
            home = Path(args.home).expanduser()
            if not home.is_dir():
                raise CostError("--home is not a folder")
            bring_up_to_date(
                home, Path(args.dir).expanduser(), Path(args.changes).expanduser() if args.changes else None
            )
        found = gather(
            Path(args.dir),
            changes_file=Path(args.changes).expanduser() if args.changes else None,
            before_days=args.before_days,
            until=until,
            check_log=Path(args.check_log).expanduser() if args.check_log else None,
            lessons_file=Path(args.lessons_file).expanduser() if args.lessons_file else None,
            place_sections=args.place_sections,
        )
        written = write(Path(args.dir), found) if args.write else None
    except CostError as error:
        print(f"satis_counter.saved: {error}", file=sys.stderr)
        return 2
    except OSError as error:
        print(
            f"satis_counter.saved: saved/days.jsonl cannot be written ({type(error).__name__})",
            file=sys.stderr,
        )
        return 2
    if args.json:
        found["written_lines"] = written
        if not args.with_text:
            found.pop("record_jobs")  # names: with --with-text only
        for job in found["jobs"]:
            job.pop("forecast_recorded", None)  # the page's own: `forecast_tokens_a_day` says null
            name = job.pop("name")
            if args.with_text:
                job["label"] = name
            else:
                for change in job["changes"]:
                    change.pop("note")
        print(json.dumps(found, indent=1, sort_keys=True))
    else:
        print(describe(found, with_text=args.with_text))
    if written is not None and not args.json:
        print(
            f"Written: saved/days.jsonl, {written} line{'' if written == 1 else 's'} (readable by you only)."
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
