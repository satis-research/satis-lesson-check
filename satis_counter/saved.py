"""What a change to a scheduled job saved: a before/after count on one agent, not an experiment.

    python3.12 -m satis_counter.saved note --home ~/.hermes --dir ~/agent-counter --job ID --what WHAT
        [--from satis|elsewhere] [--day YYYY-MM-DD] [--note TEXT]
    python3.12 -m satis_counter.saved --dir ~/agent-counter [--home ~/.hermes] [--changes FILE]
        [--before-days 14] [--whole-before] [--until YYYY-MM-DD] [--check-log FILE]
        [--lessons-file FILE] [--place-sections 1] [--with-text] [--json] [--write]

Recording a change: `note`, with the short id the token page (`satis_counter.where`) printed for the
job. It finds the job in the home's profiles as the token page does, brings the cost record in
`--dir` up to date from that job's profile (what `satis_counter.cost --state-db` does; a folder whose
record is another profile's is refused), and appends one line to `<dir>/changes.jsonl` (made
readable by you only): the job's name as the cost record has it, `what`, `from` and the day (today
unless `--day`). When the job is one of the token page's cuts now, `from` is "satis" unless you say
`--from elsewhere`, and the line carries the page's forecast: `{"tokens_a_day": N, "kind": ...,
"window_days": 14, "basis": "a_day"}` (a line written before the page replayed has 3; for a cut the
page words per run, `basis` "a_run" and `tokens_a_run`; for a trade,
`basis` "trade" and `tokens_a_day` null), and beside the token figure
the same cost-weighted (`weighted_a_day`, `weighted_a_run` or `takes_weighted_a_day`) and the cut's
`share_of_cost` (a line written before has neither: both are optional). Any other job is "elsewhere"
unless you say `--from satis`, with no forecast, and `note` says which pages it read. A forecast is
recorded only beside the change it was made for: with `--from elsewhere` the line carries none; nor
does it when the page's cut was a pre-check and `--what` is `model`, `schedule`, `prompt` or `other`,
or the cut was a smaller model (and not a trade) and `--what` is `gate`, `schedule`, `prompt` or
`other`: `from` is then "elsewhere" too unless you say `--from satis`, and `note` says so. It prints
the job by its short id, never its name, and the command to run in a week. A Hermes home only.

It reads only: `<dir>/cost/runs.jsonl` and `<dir>/cost/coverage.json` (written by
`python3.12 -m satis_counter.cost`), your changes file (`--changes`, default `<dir>/changes.jsonl`) and,
for the add-on's own use, the nightly review's `<dir>/usage.jsonl`, the check's log (`--check-log`)
and your lesson file (`--lessons-file`). It calls no model and uses no
network. It writes nothing unless `--write` is given: then `<dir>/saved/days.jsonl`, one line per job
and day after a change, each with the job's name (your own, so the file is readable by you only),
rewritten whole each time.

Or write the line yourself. The changes file is yours, one JSON object a line: `{"day":
"2026-12-05", "job": "<the job's name as the cost record has it>", "what": "gate" | "model" |
"schedule" | "prompt" | "stopped" | "other", "from": "satis" | "elsewhere", "note": "<optional>",
"forecast": <optional, as `note` writes it>}`. `from` says whether a Satis page proposed the change.
In a line you write it has no default, so nothing is credited to Satis unless you say so. With
`--home`, `job` may also be the job's short id as the token page prints it (8 or more characters of
the id): it is read as that job's name; an id that starts the ids of several jobs is refused with
their count. A faulty line stops the command with its line number and the field, never the line's
content.

With `--home`, the page first brings the cost record up to date from the profile that ran the
changed jobs, as `note` does. The forecast beside the measured: for a job whose first change carries
a forecast in tokens a day, one line sets it beside the median of what the after days saved and how
many of them were below every before day (with fewer than 3 after days: too few to compare); in
cost-weighted tokens when the forecast carries them, else in tokens, and it says which. For a
forecast a run (a job that did not run every day), the line sets it beside what the after days saved
in all and their runs, by the same rules. Two numbers side by side; nothing here says whether the
forecast was right. A first change that carries a forecast it does not go with (its `from` is
"elsewhere", or its `what` is not the forecast's cut by `note`'s rule above; a trade is left as it is)
is read as carrying none, and one line says that a forecast is recorded and is not compared.

With `--home`, a changed job that is not live there now (paused, finished or a one-off in its
profile's jobs file) and has no change noted `stopped` gets one line saying so: its days without a run
since then read as saved. The page does not know the day it was paused and leaves no day out for it.

What a line means. A job's scheduled runs and their side calls (auxiliary lines with the run's mark,
counted on the run's day) are counted. A day's tokens are the four token counts of the job's runs
that day and of their side calls (input, cache write, cache read, output); cost-weighted, each weighed by
its list-price ratio to fresh input (`weights.weighted`); `uncached` (in `--json` and `--write` only)
leaves out the cache reads. Fires are the distinct runs that day (a line written before lines
carried a run's mark counts as one). A day the record covers with no run is 0 fires and 0 tokens,
from the job's first day in the record on. The before days are the up to `--before-days` covered
days before the job's first change that are not before its first day in the record (a job made
halfway through the record did not run 0 times before it existed); with fewer than 3 the job is
listed as "too few days before" and is in no sum. The before days stop at a change of schedule the
record shows: when the job ran on each of the 3 before days nearest the change, and `m` is the median
of their runs a day, a day with a run is off when it has more than twice `m` runs or fewer than half;
going back from the fourth nearest day over the days that have a run, the first off day whose next
older day with a run is off too ends the window, and the before days are all the days after it. One
odd day alone is kept. The rule passes over days with no run (they say nothing about how often the job
runs when it runs), so a job that runs on weekdays only keeps its window, and a job that was paused and
came back at the same rate keeps its pause in the before days. A job with a day of no run among those
3 keeps the whole window. The page says how many days it left out and the runs a day on each side (the
median of the left-out days that have a run); `--whole-before` switches the rule off, and `note`
counts by it.
The day of a change is in neither window. Every
later covered day up to `--until` that is not the day of another change of the job is an after day,
under all the job's changes made by then (without `--until` the page stops the day before the
record's last day, which the nightly count leaves a part of a day): a second change does not split
the saving, the days after it go to both together. Saved on a day is the median of the before days
less that day; it can be negative. A day below every before day is counted apart: a day inside the
before days' spread looks like an ordinary day. A job that did not run on every before day is measured
against the before days' mean instead (their median would be 0, or one run's size), its forecast line
sets the forecast beside the after days' mean saving, and its days below every before day are not
counted, and every line that gives it gives also how many runs the after days held beside how many
the before days' rate gives, with one more line when they differ by a whole run or more (the mean moves
with that count on a short window). A day the cost record has no log for (`coverage.json` "gaps":
the agent's log had rotated past it, or past a part of it, before `cost` ran again, with the part day
after it; or a line of it did not read when `cost` ran) is in neither window. Nor is a day on which the
job ran and all its runs and their side calls together used 0 tokens: such a run failed or was refused
before the model answered, which is not a saving; the page says how many days it left out for this. A
day with some runs at 0 and some above stays, and so does a day with no run. While a line of the cost
record does not read, no saving is counted at all: the day it was of would look cheaper than it was,
and which day that is cannot be told. A day is credited to
"satis" only when every change in force came from a Satis page, to "both" when some did. A job with
no run under its name on any of 3 or more after days, while a job name first seen in the record on or
after its first change is there, is not counted (it may have been renamed; jobs are matched by name;
not for a job noted `stopped`). A job noted `stopped` beside the forecast of a pre-check or a smaller
model gets one line: the forecast was for that cut, and stopping removes every run.

The add-on's own use, on the days credited to "satis", has three parts. The nightly review: its
tokens, read as the weekly receipt reads them. The check: its asks before a tool call and its prompt
characters from its log, over `CHARS_PER_TOKEN`. The placed lessons: when the start log
(`starts.jsonl` beside `--check-log`) can be read, about the characters placed in each session over
`CHARS_PER_TOKEN`, times that session's model calls on those days (the cost record's lines of the
session whose class does not start with "auxiliary"), at 1.8 characters a token (the receipt's rate; the
token page uses 4, so this counts the add-on's use higher, never lower); a session given no
lessons (held out, a skipped platform) counts nothing. Without a start log: at most the characters of
the block(s) the add-on builds from the lesson file as it is today, over `CHARS_PER_TOKEN`, times the
agent's model calls on those days; an upper bound, since after a session's first call the block is
mostly read from the cache, and the file may have held fewer lessons on those days. A part whose file
is not given, or is not there, reads "none counted" and names its default (the check and place are off
unless switched on); a part whose file cannot be read, or that has no cost record, is "not known". The
net line is the saving credited to "satis" less the parts that are known, and names the parts of each
kind it leaves out. Not counted: the
check's answers, which its log does not record.

Limits. This is a before/after count on one agent, not an experiment: nothing was held back to
compare with, and a job's work varies from day to day. The schedule rule looks at runs a day only; a
job that kept its schedule and changed its work is not seen. The factor of two is our choice, from one
real case. Tokens only, no `--prices`: the receipt's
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
import copy
import io
import json
import math
import os
import re
import shlex
import sqlite3
import statistics
import textwrap
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from . import cost, receipt
from .cost import CostError, _usage
from .weights import family, weighted
from .weights import note as weights_note

WHATS = ("gate", "model", "schedule", "prompt", "stopped", "other")
FROMS = ("satis", "elsewhere")
HEADINGS = ("satis", "elsewhere", "both")
#: Under this many before days a job's saving is not reckoned.
MIN_BEFORE = 3
#: At most this many covered days before a job's first change are its before days (--before-days).
BEFORE_DAYS = 14
#: The weighing rule a note's forecast was made by: 2 since build 58 (a cache read by its model's ratio).
WEIGHTS_RULE = 2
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
    """A forecast figure: null or a finite number (NaN, Infinity, ints past a float are refused; walk 11)."""
    if value is None:
        return True
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return False
    try:
        return math.isfinite(float(value))
    except OverflowError:  # an int too large for a float
        return False


def _forecast_a_day(change: dict[str, Any]) -> float | None:
    """The tokens a day the token page forecast for a change, when the change carries that number."""
    forecast = change.get("forecast")
    return forecast.get("tokens_a_day") if isinstance(forecast, dict) else None


def _forecast_weighted_a_day(change: dict[str, Any]) -> float | None:
    """The weighted tokens a day the token page forecast, when the change carries that number (a line
    written before build 51 does not: then None, and the page compares tokens)."""
    forecast = change.get("forecast")
    return forecast.get("weighted_a_day") if isinstance(forecast, dict) else None


def _forecast_a_run(change: dict[str, Any]) -> tuple[float | None, float | None]:
    """The tokens and the weighted tokens a run the token page forecast for a change to a job that did
    not run every day (`basis` "a_run"); (None, None) for any other forecast or none."""
    forecast = change.get("forecast")
    if not isinstance(forecast, dict) or forecast.get("basis") != "a_run":
        return None, None
    return forecast.get("tokens_a_run"), forecast.get("weighted_a_run")


#: Build 65: the `what`s that are another change than the page's cut, by the cut's kind. `stopped` is in
#: none: a stopped job keeps the forecast and gets `OTHER_CUT`.
OTHER_CHANGES = {
    "add_pre_check": ("model", "schedule", "prompt", "other"),
    "tighten_pre_check": ("model", "schedule", "prompt", "other"),
    "smaller_model": ("gate", "schedule", "prompt", "other"),
}


def _another_change(what: str, forecast: dict[str, Any]) -> bool:
    """Whether a change of this `what` is another one than the cut the forecast was made for. A trade
    carries no saving to compare: never."""
    kind = forecast.get("kind")
    if forecast.get("basis") == "trade" or not isinstance(kind, str):
        return False
    return what in OTHER_CHANGES.get(kind, ())


def _not_the_forecasts_change(change: dict[str, Any]) -> bool:
    """Whether a recorded change carries a forecast (not a trade) that was not made for it."""
    forecast = change.get("forecast")
    if not isinstance(forecast, dict) or forecast.get("basis") == "trade":
        return False
    return change["from"] == "elsewhere" or _another_change(change["what"], forecast)


#: A `job` in a line you write that may be a job's short id (8 or more hex digits): with --home, looked up.
SHORT_ID = re.compile(r"[0-9a-f]{8,}")


def read_changes(path: Path, home: Path | None = None) -> list[dict[str, Any]]:
    """The changes, in the file's order. Raises `CostError` naming a faulty line and field, never its text.

    With `home`, a `job` of 8 or more hex digits that starts the id of a job of the home (found as
    `note` finds it) is that job: its name by the cost record's rule, read from its profile's database.
    Several such jobs: refused, with their count. None: the `job` is a name, as without `home`."""
    if not path.is_file():
        raise CostError("no changes recorded yet: record one with `saved note` (or give --changes FILE)")
    try:
        lines = cost.file_lines(path)
    except (OSError, UnicodeDecodeError):
        raise CostError("the changes file cannot be read") from None
    changes = []
    for number, line in enumerate(lines, start=1):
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
            not isinstance(forecast, dict)
            or not _number_or_none(forecast.get("tokens_a_day"))
            or not _number_or_none(forecast.get("weighted_a_day"))
            or not _number_or_none(forecast.get("tokens_a_run"))
            or not _number_or_none(forecast.get("weighted_a_run"))
        ):
            raise CostError(
                f"{where}: `forecast` must be an object whose `tokens_a_day`, `weighted_a_day`,"
                " `tokens_a_run` and `weighted_a_run` are each a finite number or null"
            )
        changes.append(
            {"day": _date(row["day"]), "job": row["job"].strip(), "what": row["what"], "from": row["from"]}
            | {"note": row.get("note"), "line": number, "forecast": forecast}
            | {"shared_name": row.get("shared_name") is True, "weights": row.get("weights")}
        )
    if not changes:
        raise CostError("the changes file holds no change")
    if home is not None:
        built = None
        for change in changes:
            if not SHORT_ID.fullmatch(change["job"]):
                continue
            if built is None:
                built = _page(home)
            try:
                p, job_id, _page_built, _w = _find_job(home, change["job"], built=built)
            except NoteError as error:
                if str(error) in (NO_SUCH_ID, NO_JOBS):
                    continue  # no job of the home has such an id: a name, as without --home
                raise CostError(f"the changes file, line {change['line']}: {error}") from None
            try:
                change["job"] = _db_job_name(p, job_id)[0]
            except NoteError as error:
                raise CostError(f"the changes file, line {change['line']}: {error}") from None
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


def _gaps(folder: Path) -> set[date]:
    """Build 54 (review H2): the days `cost` found no log for when it brought the record up to date
    (`coverage.json` "gaps", each [from, to]; the first day after a gap, which the log holds only a
    part of, is in it). They are in no window: a day with no log is not a day with no run."""
    try:
        noted = json.loads((folder / "cost" / "coverage.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return set()
    out: set[date] = set()
    for pair in noted.get("gaps") or [] if isinstance(noted, dict) else []:
        if isinstance(pair, list) and len(pair) == 2:
            lo, hi = (_date(v) for v in pair)
            if lo and hi and lo <= hi:
                out.update(_span(lo, hi))
    return out


AUXILIARY = "auxiliary: "


def _add(
    days: dict[date, list[Any]],
    day: date,
    row: dict[str, Any],
    *,
    fire: bool = True,
    models: set[str | None] | None = None,
) -> None:
    """Add a line's four token counts to the day's tokens, uncached and weighted (by the line's own
    model, a line being a sum: no long-prompt step); with `fire`, its run. `models` gets the model."""
    usage = row["usage"] if isinstance(row.get("usage"), dict) else {}
    count = {key: int(receipt._number(usage.get(key)) or 0) for key in COUNTS}
    line = days.setdefault(day, [0, 0, set(), 0, 0.0])
    line[0] += sum(count.values())
    line[1] += sum(count.values()) - count["cache_read"]
    line[4] = round(line[4] + weighted(count, row.get("model")), 1)
    if models is not None:
        models.add(family(row.get("model")))
    if not fire:
        return
    if isinstance(row.get("session"), str):
        line[2].add(row["session"])
    else:
        line[3] += 1  # a line without a run's mark is one fire


def _damaged(folder: Path) -> int:
    """How many lines of the cost record do not read (`cost.read_record`)."""
    path = folder / "cost" / "runs.jsonl"
    try:
        return len(cost.read_record(path)[1]) if path.is_file() else 0
    except OSError:
        raise CostError("cost/runs.jsonl cannot be read") from None


def _by_job(
    folder: Path, jobs: set[str]
) -> tuple[dict[str, dict[date, dict[str, int]]], dict[str, date | None], set[str | None]]:
    """Job -> day -> tokens, uncached, weighted (by `weights`) and fires, from the scheduled lines of
    the runs file and their side calls (build 55: auxiliary lines carrying a run's mark, counted on
    the run's day, adding no fire); every job the runs file holds a scheduled line of, with its
    first day there (None when no line of it has a day); and the weights' table names of the models
    of the lines weighed (`weights.family`; None for any other model)."""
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
    held: dict[str, date | None] = {}
    runs: dict[str, tuple[date, str]] = {}  # a run's mark -> its earliest day and its job
    models: set[str | None] = set()
    for row in rows:
        job, day = row.get("job"), _date(row.get("day"))
        if row.get("class") == "scheduled" and isinstance(job, str) and job.strip():
            seen = held.get(job.strip())
            held[job.strip()] = day if seen is None or (day is not None and day < seen) else seen
        if row.get("class") != "scheduled" or not isinstance(job, str) or job.strip() not in jobs or not day:
            continue
        _add(sums[job.strip()], day, row, models=models)
        mark = row.get("session")
        if isinstance(mark, str) and (mark not in runs or day < runs[mark][0]):
            runs[mark] = (day, job.strip())
    # The side calls of a run (the agent's background review, title, summary of that session): a run
    # a gate removes takes them with it, and the token page's forecast counts them (`where._cuts`).
    # None is the add-on's own use, which `_own_use` reads from the add-on's own logs.
    for row in rows:
        kind, mark = row.get("class"), row.get("session")
        if isinstance(kind, str) and kind.startswith(AUXILIARY) and isinstance(mark, str) and mark in runs:
            day, job = runs[mark]
            _add(sums[job], day, row, fire=False, models=models)
    by_day = {
        job: {
            day: {"tokens": t, "uncached": u, "weighted": wt, "fires": len(m) + n}
            for day, (t, u, m, n, wt) in days.items()
        }
        for job, days in sums.items()
    }
    return by_day, held, models


def _r(value: float) -> float:
    """One decimal, and a whole number as an int (the numbers of a job measured against a mean)."""
    value = round(value, 1)
    return int(value) if value == int(value) else value


def _mean(values: Any) -> float:
    return _r(statistics.fmean(values))


def _spread(values: list[int]) -> dict[str, float]:
    return {"least": min(values), "median": statistics.median(values), "most": max(values)}


def _no_tokens(day: dict[str, Any] | None) -> bool:
    """Build 74b: a day the job ran on and used no tokens (a run that failed or was refused before the
    model answered; a line with no token count adds 0). In neither window. A day with no run is not one."""
    return day is not None and day["fires"] > 0 and day["tokens"] == 0


def _before_span(
    days: dict[date, Any],
    covered: tuple[date, date],
    first: date,
    before_days: int,
    gaps: set[date] = frozenset(),  # type: ignore[assignment]
    whole: bool = False,
) -> tuple[list[date], dict[str, Any] | None]:
    """A job's before days for a change on `first`: from the latest of the record's first day,
    `before_days` days back and the job's first day in the record, to the day before the change (not
    past the record's last day), without the days in `gaps` and those that ran on no tokens
    (`_no_tokens`), stopped at a change of schedule unless `whole` (build 65); and that break
    (`_schedule_break`), or None. `saved` and `saved note` both count by this."""
    lo, hi = covered
    # A job's before days start at its first day in the record: the days before it first ran are not
    # days it ran 0 times (it did not exist yet), so they would read as a saving the wrong way.
    start = max(lo, first - timedelta(days=before_days), min(days, default=lo))
    before = _span(start, min(hi, first - timedelta(days=1)))
    before = [d for d in before if d not in gaps and not _no_tokens(days.get(d))]
    broke = None if whole else _schedule_break([days[d]["fires"] if d in days else 0 for d in before])
    if broke is None:
        return before, None
    k, then, since = broke
    return before[k:], {
        "left_out_days": k,
        "last_left_out": before[k - 1].isoformat(),
        "runs_a_day_then": then,
        "runs_a_day_since": since,
    }


#: A before day with a run is off when its runs are more than this many times the median of the nearest
#: days, or fewer than that median over it. Our choice, from one real case.
OFF_FACTOR = 2


def _schedule_break(runs: list[int]) -> tuple[int, float, float] | None:
    """Build 65: where the runs a day (in order of date) show a change of schedule: how many of the
    oldest days are before it, the median runs a day of those that have a run, and the median since (of
    the `MIN_BEFORE` nearest days). A day with no run is passed over: a weekend is not a schedule. None:
    no such break, too few days, or a nearest day with no run."""
    nearest = runs[-MIN_BEFORE:]
    if len(nearest) < MIN_BEFORE or not all(nearest):
        return None
    since = statistics.median(nearest)
    older = [(i, n) for i, n in enumerate(runs[:-MIN_BEFORE]) if n]
    off = [n > OFF_FACTOR * since or n < since / OFF_FACTOR for _i, n in older]
    for at in range(len(older) - 1, 0, -1):
        if off[at] and off[at - 1]:
            return older[at][0] + 1, statistics.median(n for _i, n in older[: at + 1]), since
    return None


#: The page's line and `note`'s for days left out by `_schedule_break`.
BREAK_WORDS = (
    "the before days start {first}: on the {k} days before it this job ran about {then} time{s} a day, "
    "against {since} since; those days are left out"
)


def _break_said(first: str, broke: dict[str, Any]) -> str:
    then, since = broke["runs_a_day_then"], broke["runs_a_day_since"]
    return BREAK_WORDS.format(
        first=first, k=broke["left_out_days"], then=_n(then), s="" if then == 1 else "s", since=_n(since)
    )


def _job(
    changes: list[dict[str, Any]],
    days: dict[date, dict[str, int]],
    covered: tuple[date, date],
    until: date,
    before_days: int,
    gaps: set[date] = frozenset(),  # type: ignore[assignment]
    whole_before: bool = False,
) -> dict[str, Any]:
    """One job's before days, change days and after days, with the saving of each after day (a day
    the record has no log for is in neither window)."""
    zero = {"tokens": 0, "uncached": 0, "weighted": 0.0, "fires": 0}
    first, (lo, hi) = changes[0]["day"], covered
    # Build 65: a forecast made for another change is read as none, by every figure and line below.
    not_for_this = _not_the_forecasts_change(changes[0])
    if not_for_this:
        changes = [changes[0] | {"forecast": None}, *changes[1:]]
    changed = {c["day"] for c in changes}
    before, broke = _before_span(days, covered, first, before_days, gaps, whole_before)
    known = len(before) >= MIN_BEFORE
    # Build 74b: the days left out for no tokens, in the before window (from its first day when a change
    # of schedule ended it) and after the change.
    window = _span(before[0] if broke else max(lo, first - timedelta(days=before_days)), hi)
    no_tokens = [d for d in window if d not in changed and d not in gaps and _no_tokens(days.get(d))]
    out: dict[str, Any] = {
        "changes": [
            {"n": n, "day": c["day"].isoformat(), "what": c["what"], "from": c["from"], "note": c["note"]}
            for n, c in enumerate(changes, start=1)
        ],
        "in_record": bool(days),
        "known": known,
        "before": {"days": len(before), "schedule_break": broke}
        | ({"from": before[0].isoformat()} if broke else {}),
        "no_token_days": {
            "before": sum(d < first for d in no_tokens),
            "after": sum(first < d <= until for d in no_tokens),
        },
        "forecast_not_for_this_change": not_for_this,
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
        out["before"]["weighted_median"] = statistics.median(days.get(d, zero)["weighted"] for d in before)
        # Build 54 (review H1): a job that did not run on every before day is measured against the
        # before days' mean, not their median: with days of no run among them the median is 0 (or one
        # run's size), and each after day's saving would be off in sign and size.
        every_day = all(days.get(d, zero)["fires"] for d in before)
        out["before"]["baseline"] = "median" if every_day else "mean"
        if every_day:
            base = {"tokens": out["before"]["tokens"]["median"]}
            base |= {key: out["before"][f"{key}_median"] for key in ("uncached", "weighted")}
        else:
            base = {
                key: _mean(days.get(d, zero)[key] for d in before)
                for key in ("tokens", "uncached", "weighted")
            }
        out["before"]["base"] = base
    after = []
    for d in _span(first + timedelta(days=1), min(hi, until)):
        if d in changed or d in gaps or _no_tokens(days.get(d)):
            continue
        in_force = [(n, c) for n, c in enumerate(changes, start=1) if c["day"] < d]
        froms = {c["from"] for _n, c in in_force}
        line = {"day": d.isoformat(), "changes": [n for n, _c in in_force], **days.get(d, zero)}
        line["from"] = froms.pop() if len(froms) == 1 else "both"
        if known:
            less = (lambda a, b: a - b) if every_day else (lambda a, b: _r(a - b))
            line["saved"] = less(base["tokens"], line["tokens"])
            line["saved_uncached"] = less(base["uncached"], line["uncached"])
            line["saved_weighted"] = less(base["weighted"], line["weighted"])
            # Against a mean (a job that did not run every day) the least before day is 0: not counted.
            line["below_every_before_day"] = (
                line["tokens"] < out["before"]["tokens"]["least"] if every_day else False
            )
        after.append(line)
    out["after_days"] = after
    out["after"] = {
        key: sum(line[key] for line in after) for key in ("tokens", "uncached", "weighted", "fires")
    }
    out["after"]["days"] = len(after)
    if known:
        out["after"] |= {
            key: _r(sum(line[key] for line in after))
            if out["before"]["baseline"] == "mean"
            else sum(line[key] for line in after)
            for key in ("saved", "saved_uncached", "saved_weighted")
        }
        out["after"]["below_every_before_day"] = sum(line["below_every_before_day"] for line in after)
        if out["before"]["baseline"] == "mean":
            # Build 55 (A26): the runs the before days' rate gives over the after days. Against a mean,
            # how many runs a short window happens to hold moves the figure; the page shows both counts.
            rate = statistics.fmean(days.get(d, zero)["fires"] for d in before)
            out["after"]["runs_expected"] = _r(rate * len(after))
    # Build 55 (A23): what the first change was and what kind of cut the page forecast, so a stopped job
    # set beside a pre-check's forecast can say the forecast was for another change.
    first_forecast = changes[0].get("forecast")
    # Build 58: a note written before it (no "weights", or 1) weighed its forecast with a cache read at 0.1
    # on every model; `note` writes "weights": 2 from then on.
    out["forecast_earlier_rule"] = any(
        c.get("forecast") is not None and c.get("weights") in (None, 1) for c in changes
    )
    out["first_what"] = changes[0]["what"]
    out["forecast_kind"] = first_forecast.get("kind") if isinstance(first_forecast, dict) else None
    # The token page's forecast (on the first change, when it carries a number) beside what was measured.
    forecast = _forecast_a_day(changes[0])
    comparable = forecast is not None and known and len(after) >= MIN_AFTER
    out["forecast_tokens_a_day"] = forecast
    out["forecast_recorded"] = changes[0].get("forecast") is not None
    out["first_from"] = changes[0]["from"]  # only a Satis page's change could carry a forecast
    out["days_after"] = len(after)
    # Against a mean the after days' saving is averaged too: a median of days with and without a run
    # is again the size of one of them (build 54).
    middle = statistics.median if out["before"].get("baseline") == "median" else _mean
    out["measured_basis"] = out["before"].get("baseline")
    out["measured_median_a_day"] = middle(line["saved"] for line in after) if comparable else None
    # The same in weighted tokens, when the forecast carries its weighted figure (build 51 on).
    weighed = _forecast_weighted_a_day(changes[0])
    out["forecast_weighted_a_day"] = weighed
    out["measured_weighted_median_a_day"] = (
        middle(line["saved_weighted"] for line in after) if comparable and weighed is not None else None
    )
    out["days_below"] = (
        out["after"]["below_every_before_day"] if comparable and out["measured_basis"] == "median" else None
    )
    # Build 53: a forecast the page made per run (a job that does not run every day) beside the after
    # days' saving in all and their runs. New keys only; None when the forecast is not per run.
    run_tokens, run_weighed = _forecast_a_run(changes[0])
    out["forecast_tokens_a_run"], out["forecast_weighted_a_run"] = run_tokens, run_weighed
    per_run = (run_tokens is not None or run_weighed is not None) and known and len(after) >= MIN_AFTER
    out["measured_saved_after"] = out["after"]["saved"] if per_run else None
    out["measured_weighted_saved_after"] = out["after"]["saved_weighted"] if per_run else None
    out["runs_after"] = out["after"]["fires"] if per_run else None
    return out


def _window(day: str) -> tuple[float, float]:
    start = datetime.combine(date.fromisoformat(day), datetime.min.time())
    return start.timestamp(), (start + timedelta(days=1)).timestamp()


NONE_COUNTED = ("not_given", "not_there")
OFF = {
    "review": "the nightly review has not run with this folder",
    "check": "the check is off unless you switched it on",
    "placed": "place is off unless you switched it on",
}


def _not_known(why: str, kind: str = "unreadable") -> dict[str, Any]:
    """A part not counted. `kind` (`why_kind`): "not_given" (its option was not given), "not_there" (the
    path given is not a file; for the review, no usage.jsonl in --dir) or "unreadable" (any other reason).
    The first two read as "none counted" and name the default (off); "unreadable" stays "not known"."""
    return {"known": False, "why": why, "tokens": None, "why_kind": kind}


def none_counted(part: dict[str, Any]) -> bool:
    """A part with no file to count from: none counted, not a missing fact."""
    return not part["known"] and part.get("why_kind") in NONE_COUNTED


def uncounted_words(key: str, part: dict[str, Any]) -> str:
    """The words after "<part>: " for a part not counted."""
    if none_counted(part):
        return f"none counted ({part['why']}; {OFF[key]})"
    return f"not known ({part['why']})"


def _review_use(folder: Path, days: list[str]) -> dict[str, Any]:
    """The nightly review's tokens on these days, as the receipt reads them."""
    if not (folder / "usage.jsonl").is_file():
        return _not_known("no usage.jsonl in --dir", "not_there")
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
        return _not_known("give --check-log FILE", "not_given")
    if not path.is_file():
        return _not_known("the check's log is not there", "not_there")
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
        return _not_known("give --lessons-file FILE", "not_given")
    try:
        from satis_lesson_check import core
    except ImportError:
        return _not_known("the `satis_lesson_check` folder is not beside `satis_counter`")
    if not path.is_file():
        return _not_known("the lesson file is not there", "not_there")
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
    home: Path | None = None,
    whole_before: bool = False,
    states: dict[str, tuple[str, str]] | None = None,
) -> dict[str, Any]:
    """Everything the page says, as numbers and days. Raises `CostError` when an input cannot be read.
    With `home`, a short job id in the changes file is read as that job (`read_changes`). `states`: what
    `bring_up_to_date` found of the changed jobs in the home (`_states_now`)."""
    folder = Path(folder).expanduser()
    if not folder.is_dir():
        raise CostError("no such folder (give the counter's --dir)")
    if before_days < MIN_BEFORE:
        raise CostError(f"--before-days is {MIN_BEFORE} or more")
    if place_sections not in (1, 2):
        raise CostError("--place-sections is 1 or 2")
    changes = read_changes(changes_file or folder / "changes.jsonl", home)
    covered = _coverage(folder)
    gaps = _gaps(folder)
    # The record's last day is the day the nightly count ran: a part of a day, which would read as
    # a saving. Without --until the page stops the day before it.
    until = until or max(covered[0], covered[1] - timedelta(days=1))
    names: list[str] = []
    for change in sorted(changes, key=lambda c: (c["day"], c["line"])):
        if change["job"] not in names:
            names.append(change["job"])
    record, held, models = _by_job(folder, set(names))
    jobs = []
    for i, name in enumerate(names, start=1):
        own = sorted((c for c in changes if c["job"] == name), key=lambda c: (c["day"], c["line"]))
        job = {"label": f"j{i}", "name": name}
        job |= _job(own, record[name], covered, until, before_days, gaps, whole_before)
        job["status_now"], job["short_id"] = (states or {}).get(name, (None, None))
        if any(c["shared_name"] for c in own):  # `saved note` warned: more than one job has this name
            job["shared_name"] = True
        if not job["in_record"]:  # not in the cost record: listed, and in no sum
            job |= {"known": False, "after_days": [], "measured_median_a_day": None, "days_below": None}
            job |= {"measured_saved_after": None, "measured_weighted_saved_after": None, "runs_after": None}
        elif new_names := _renamed(own, job, held):
            job |= {"known": False, "why": "renamed", "new_names": new_names}
            job["new_names_count"] = len(new_names)
            job |= {"measured_median_a_day": None, "measured_weighted_median_a_day": None, "days_below": None}
            job |= {"measured_saved_after": None, "measured_weighted_saved_after": None, "runs_after": None}
        jobs.append(job)
    by_day: dict[str, dict[str, dict[str, float]]] = {}
    for job in jobs:
        for line in job["after_days"] if job["known"] else []:
            sums = by_day.setdefault(
                line["day"], {h: {"tokens": 0, "uncached": 0, "weighted": 0.0} for h in HEADINGS}
            )
            sums[line["from"]]["tokens"] += line["saved"]
            sums[line["from"]]["uncached"] += line["saved_uncached"]
            sums[line["from"]]["weighted"] += line["saved_weighted"]
    by_day = dict(sorted(by_day.items()))
    total = {
        h: {k: sum(day[h][k] for day in by_day.values()) for k in ("tokens", "uncached", "weighted")}
        for h in HEADINGS
    }
    satis_days = sorted(
        {line["day"] for j in jobs if j["known"] for line in j["after_days"] if line["from"] == "satis"}
    )
    own = _own_use(
        folder, satis_days, check_log=check_log, lessons_file=lessons_file, place_sections=place_sections
    )
    found = {
        "method": "saved-v1",
        "what_this_is": "a before/after count on one agent, not an experiment",
        "covers": {"from": covered[0].isoformat(), "to": covered[1].isoformat()},
        "gaps": _ranges(gaps),
        # the weights' table names of the models weighed (never a raw name), for the rule's note
        "weight_models": sorted(m for m in models if m),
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
        "lines_not_read": _damaged(folder),
        "closing": list(CLOSING),
    }
    return _no_saving(found) if found["lines_not_read"] else found


#: Every figure of a job that is a saving, or is made from one.
SAVINGS = ("saved", "saved_uncached", "saved_weighted", "below_every_before_day")
MEASURED = (
    "measured_median_a_day", "measured_weighted_median_a_day", "days_below", "measured_saved_after",
    "measured_weighted_saved_after", "runs_after",
)  # fmt: skip


def _no_saving(found: dict[str, Any]) -> dict[str, Any]:
    """A line of the cost record does not read: every saving is not known (null), and no job is in a sum.
    What was counted (tokens, fires) stays as it was read."""
    for job in found["jobs"]:
        if job["known"]:
            job |= {"known": False, "why": "damaged"}
        for line in [*job["after_days"], job["after"]]:
            line |= {key: None for key in SAVINGS if key in line}
        job |= {key: None for key in MEASURED if key in job}
    nothing = {"tokens": None, "uncached": None, "weighted": None}
    return found | {"saved_by_day": {}, "saved": {h: dict(nothing) for h in HEADINGS}, "net_satis": None}


def _renamed(own: list[dict[str, Any]], job: dict[str, Any], held: dict[str, date | None]) -> list[str]:
    """Build 55 (review M2): the scheduled job names first seen in the record on or after the job's
    first change, when the job has `MIN_AFTER` or more after days and no run since the change (one that
    used no tokens is a run: its day is no after day, but the name is still in use), and its
    first change is not `stopped`; else []. Jobs are matched by name, so a job renamed at the change
    would read as wholly saved: such a job is in no sum. A gate that removed every run, with no new
    name in the record, is measured as before."""
    first = own[0]
    after = job["after_days"]
    ran = any(d["fires"] for d in after) or job["no_token_days"]["after"]
    if first["what"] == "stopped" or len(after) < MIN_AFTER or ran:
        return []
    return sorted(
        name
        for name, seen in held.items()
        if seen is not None and seen >= first["day"] and name != job["name"]
    )


def _ranges(days: set[date]) -> list[list[str]]:
    out: list[list[str]] = []
    for d in sorted(days):
        if out and date.fromisoformat(out[-1][1]) + timedelta(days=1) == d:
            out[-1][1] = d.isoformat()
        else:
            out.append([d.isoformat(), d.isoformat()])
    return out


def _n(value: float) -> str:
    return f"{value:,.0f}" if value == int(value) else f"{value:,.1f}"


def _fires(n: int) -> str:
    return f"{n:,} fire{'' if n == 1 else 's'}"


WHO = {"satis": "proposed by a Satis page", "elsewhere": "not from Satis"}
#: Build 55 (review M2): a job with no run under its name since the change while a name new since then
#: is in the record. `{new}`: the new names with --with-text, else their count.
RENAMED = (
    "  no run under this name since the change, and a job name new since then is in the record ({new}): "
    "if this job was renamed, its runs are under the new name. Not counted (in no sum). Record the change "
    "again under the new name: saved note --job {id} ..."
)
#: Build 55 (A23): the cut a forecast was for, by its kind on the token page.
CUT_WORDS = {
    "add_pre_check": "a pre-check",
    "tighten_pre_check": "a pre-check",
    "smaller_model": "a smaller model",
}
OTHER_CUT = (
    "the forecast was for the page's cut ({words}); this change stopped the job, which removes every run, "
    "so the measure is not that cut's"
)


def _runs_said(job: dict[str, Any]) -> str:
    """Build 55 (A26): ", N runs (the before days' rate gives E)" for a job measured against the mean."""
    said = _expected_said(job)
    runs = job["after"]["fires"]
    return f", {runs:,} run{'' if runs == 1 else 's'}{said}" if said else ""


def _expected_said(job: dict[str, Any]) -> str:
    """The a-run forecast line already names the runs: only " (the before days' rate gives E)"."""
    expected = job["after"].get("runs_expected")
    if job["before"].get("baseline") != "mean" or expected is None:
        return ""
    return f" (the before days' rate gives {_n(expected)})"


def _short_window_lines(job: dict[str, Any]) -> list[str]:
    """Build 55 (A26): one line when the after days hold a whole run or more off the before rate."""
    if not job.get("known") or not job["after"].get("days"):
        return []
    expected = job["after"].get("runs_expected")
    if job["before"].get("baseline") != "mean" or expected is None:
        return []
    runs = job["after"]["fires"]
    if abs(runs - expected) < 1:
        return []
    return [
        f"  a short window: {runs:,} runs where the before rate gives {_n(expected)}; "
        "the mean moves with that count"
    ]


def _other_cut_lines(job: dict[str, Any]) -> list[str]:
    """Build 55 (A23): a stopped job set beside the forecast of a pre-check or a smaller model."""
    words = CUT_WORDS.get(job.get("forecast_kind") or "")
    if job.get("first_what") != "stopped" or words is None:
        return []
    return ["  " + OTHER_CUT.format(words=words)]


#: A line of the cost record that does not read: said once at the top, and under each job in its place.
NOT_READ = (
    "{n} line{s} of the cost record do{es} not read or {are} gone, so a day may look cheaper than it was: "
    "no saving is counted."
)
NO_SAVING = "  no saving is counted: a line of the cost record does not read (above)"

#: Build 65: a job that does not run any more, by its status in the home's jobs file.
STATUS_WORDS = {"paused": "paused", "finished": "finished", "one-off": "a one-off"}
NOT_LIVE = (
    "  this job is {words} in the home now, and no change here says it was stopped: its days without a run "
    "since then read as saved. `--until DAY` ends the count before that day, or record it: saved note "
    "--job {id} --what stopped --from elsewhere --day DAY"
)


def _not_live_lines(job: dict[str, Any]) -> list[str]:
    """One line for a job not live in the home now and never noted `stopped`; no sum changes by it."""
    words = STATUS_WORDS.get(job.get("status_now") or "")
    if words is None or any(c["what"] == "stopped" for c in job["changes"]):
        return []
    return [NOT_LIVE.format(words=words, id=job["short_id"])]


def _break_lines(before: dict[str, Any]) -> list[str]:
    """One line when before days were left out at a change of schedule."""
    broke = before.get("schedule_break")
    return [f"  {_break_said(before['from'], broke)} (--whole-before counts them)"] if broke else []


def _no_token_lines(job: dict[str, Any]) -> list[str]:
    """Build 74b: one line when days were left out of either window because the job ran on no tokens."""
    n = sum(job["no_token_days"].values())
    if not n or not job["in_record"] or job.get("why") in ("renamed", "damaged"):
        return []
    return [
        f"  {n} day{'' if n == 1 else 's'} left out: the job ran and used no tokens "
        "(a failed or refused run is not a saving)."
    ]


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
    if job.get("why") == "renamed":
        names = job.get("new_names") or []
        new = (
            f"new since then: {', '.join(names)}"
            if with_text
            else f"{len(names)} new job name{'' if len(names) == 1 else 's'}"
        )
        return [*lines, RENAMED.format(new=new, id="<id>")]
    if job.get("why") == "damaged":
        return [*lines, NO_SAVING]
    after, before = job["after"], job["before"]
    after_days = f"{after['days']} day{'' if after['days'] == 1 else 's'}"
    before_days = f"{before['days']} day{'' if before['days'] == 1 else 's'}"
    if not job["known"]:
        lines.append(
            f"  too few days before: the record holds {before_days} of this job before the change "
            f"({MIN_BEFORE} needed); in no sum."
        )
        lines += _break_lines(before)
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
        f"(cost-weighted median {_n(before['weighted_median'])})",
        f"    fires a day: median {_n(f['median'])}, least {f['least']:,}, most {f['most']:,}",
    ]
    mean = before.get("baseline") == "mean"
    if mean:
        base = before["base"]
        lines.append(
            f"    the job did not run on every before day: measured against their mean, {_n(base['tokens'])} "
            f"tokens a day (cost-weighted {_n(base['weighted'])})"
        )
    lines += _break_lines(before)
    if not after["days"]:
        none = "no day to count" if job["no_token_days"]["after"] else "no day yet"
        lines.append(f"  after: {none} (the record covers to {covers_to}, the page counts to {until})")
        return lines
    lines.append(
        "  after, a day [changes in force]: fires, tokens, saved = the before "
        f"{'mean' if mean else 'median'} less the day"
    )
    for d in job["after_days"]:
        flag = ", below every before day" if d["below_every_before_day"] else ""
        lines.append(
            f"    {d['day']} [{'+'.join(map(str, d['changes']))}]: {_fires(d['fires'])}, "
            f"{d['tokens']:,} tokens, saved {_n(d['saved'])} (cost-weighted {_n(d['saved_weighted'])}){flag}"
        )
    lines += [
        f"  after: {after_days}, {_fires(after['fires'])}, {after['tokens']:,} tokens; "
        f"saved {_n(after['saved'])} tokens (cost-weighted {_n(after['saved_weighted'])}){_runs_said(job)}",
        f"  days below every before day: {after['below_every_before_day']} of {after['days']}"
        if not mean
        else "  days below every before day: not counted (some before days had no run)",
    ]
    return lines


#: Build 65: under a job whose first change carries a forecast made for another change.
NOT_COMPARED = (
    "  a forecast is recorded beside this change, but the change is not the cut it was made for: not compared"
)


def _forecast_lines(job: dict[str, Any]) -> list[str]:
    """The token page's forecast beside what was measured: two numbers side by side, no verdict."""
    if job.get("forecast_not_for_this_change"):
        return [NOT_COMPARED]
    if job.get("why") in ("renamed", "damaged"):
        return []  # in no sum: its lines say why, in place of what was measured
    forecast = job.get("forecast_tokens_a_day")
    per_run = (job.get("forecast_tokens_a_run"), job.get("forecast_weighted_a_run"))
    if forecast is None and per_run != (None, None):
        return _forecast_run_lines(job)
    if forecast is None:
        # "none recorded" only for a change a Satis page proposed: a change made elsewhere has none to record
        if job.get("forecast_recorded", True) or job.get("first_from") != "satis":
            return []
        return ["  forecast: none recorded"]
    # Weighted tokens when the forecast carries them (a line `note` wrote from build 51 on), else tokens.
    weighed = job.get("forecast_weighted_a_day")
    unit = "tokens" if weighed is None else "cost-weighted tokens"
    said = f"  the page forecast {_n(forecast if weighed is None else weighed)} {unit} a day; "
    days = job["days_after"]
    if days < MIN_AFTER:
        return [said + "too few days after to compare"]
    measured = job["measured_median_a_day"] if weighed is None else job.get("measured_weighted_median_a_day")
    if measured is None:
        return [said + "measured: not known (too few days before the change)"]
    if job.get("measured_basis") == "mean":
        return [
            said + f"measured: mean {_n(measured)} {unit} a day over {days} days after "
            f"(against the before days' mean: the job did not run on every one){_runs_said(job)}"
        ]
    return [
        said + f"measured: median {_n(measured)} {unit} a day over {days} days after "
        # build 56 (L5): the count of days below every before day is counted in plain tokens
        f"({job['days_below']} of {days} below every day before{'' if weighed is None else ', in tokens'})"
    ]


#: Build 58: under a job whose note's forecast was weighed before cache reads were weighed by model.
EARLIER_RULE = (
    "  The forecast was weighed by the earlier rule (cache read 0.1 on every model); the measured side by "
    "today's."
)


def _earlier_rule_lines(job: dict[str, Any]) -> list[str]:
    """Once under a job one of whose notes carries a forecast and no `"weights"` (or 1)."""
    return [EARLIER_RULE] if job.get("forecast_earlier_rule") and job.get("why") != "damaged" else []


def _forecast_run_lines(job: dict[str, Any]) -> list[str]:
    """Build 53: the page's forecast a run (for a job that did not run every day) beside the saving of
    the after days in all and their runs; the same unit rule and guards as the line a day."""
    weighed = job.get("forecast_weighted_a_run")
    unit = "tokens" if weighed is None else "cost-weighted tokens"
    number = job["forecast_tokens_a_run"] if weighed is None else weighed
    said = f"  the page forecast about {_n(number)} {unit} a run (the job did not run every day); "
    days = job["days_after"]
    if days < MIN_AFTER:
        return [said + "too few days after to compare"]
    measured = job.get("measured_weighted_saved_after" if weighed is not None else "measured_saved_after")
    if measured is None:
        return [said + "measured: not known (too few days before the change)"]
    runs = job["runs_after"]
    return [
        said + f"measured: {_n(measured)} {unit} saved over {days} days after, "
        f"{runs:,} run{'' if runs == 1 else 's'}{_expected_said(job)}"
    ]


def describe(found: dict[str, Any], *, with_text: bool = False) -> str:
    lines = [
        "What a change to a scheduled job saved: a before/after count on one agent, not an experiment",
        f"From the agent's own cost record, {found['covers']['from']} to {found['covers']['to']}; "
        f"after days up to {found['until']}. Tokens.",
        "THIS PAGE NAMES YOUR JOBS (--with-text)."
        if with_text
        else "Counts and dates only: jobs are j1, j2, ... by their first change (names with --with-text).",
        "Tokens: input, cache write, cache read and output together.",
        *textwrap.wrap(weights_note(found.get("weight_models") or ()), width=100),
    ]
    for lo, hi in found.get("gaps") or []:
        lines.append(
            f"Not whole in the record: {lo if lo == hi else f'{lo} to {hi}'} (the agent's log had rotated "
            "past it, or a line of the record did not read): in neither window."
        )
    if n := found.get("lines_not_read"):
        lines.append(
            NOT_READ.format(
                n=f"{n:,}", s="" if n == 1 else "s", es="es" if n == 1 else "", are="is" if n == 1 else "are"
            )
        )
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
            *_no_token_lines(job),
            *_forecast_lines(job),
            *_other_cut_lines(job),
            *_short_window_lines(job),
            *_earlier_rule_lines(job),
            *_not_live_lines(job),
        ]
    lines += [
        "",
        "Saved, tokens a day, by where the changes in force came from (both: some from Satis, some not)",
    ]
    if found.get("lines_not_read"):
        lines.append("  not known")
    elif not found["saved_by_day"]:
        lines.append("  no day to count: no job has 3 before days and a day after its change")
    else:
        lines.append(f"  {'day':<14}" + "".join(f"{h:>14}" for h in HEADINGS))
        for day, sums in found["saved_by_day"].items():
            lines.append(f"  {day:<14}" + "".join(f"{_n(sums[h]['tokens']):>14}" for h in HEADINGS))
        for key, word in (("tokens", "all"), ("weighted", "cost-weighted")):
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
        lines.append(f"  the nightly review: {uncounted_words('review', review)}")
    if check["known"]:
        lines.append(
            f"  the check: {check['asks']:,} ask{'' if check['asks'] == 1 else 's'}, "
            f"about {check['tokens']:,} tokens (from characters)"
        )
    else:
        lines.append(f"  the check: {uncounted_words('check', check)}")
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
        lines.append(f"  the placed lessons: {uncounted_words('placed', placed)}")
    lines += NOT_COUNTED
    if satis is None:
        return [*lines, "Net for satis: not known (a line of the cost record does not read)."]
    used = f"Net for satis: {_n(satis)} saved less {own['known_tokens']:,} used"
    if not own["left_out"]:
        lines.append(f"{used} = {_n(found['net_satis'])} tokens, over the same {own['days']} days.")
    else:
        given = [word for key, word in PARTS if key in own["left_out"] and none_counted(parts[key])]
        unknown = [word for key, word in PARTS if key in own["left_out"] and not none_counted(parts[key])]
        lines.append(
            f"{used} by the parts known = {_n(found['net_satis'])} tokens, over the same {own['days']} days;"
        )
        if given:
            lines.append(f"  no file given, none counted: {', '.join(given)}.")
        if unknown:
            lines.append(f"  left out, not known: {', '.join(unknown)}.")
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
                | {"before_median_weighted": before.get("weighted_median")}
                | {"baseline": before.get("baseline"), "before_base": before.get("base")}
                | {"what": [job["changes"][n - 1]["what"] for n in d["changes"]]}
                | {key: d.get(key) for key in ("day", "changes", "from", "fires", "tokens", "uncached")}
                | {key: d.get(key) for key in ("weighted", "saved_weighted")}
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
        if ONLY_FAILED.fullmatch(why_text):
            raise OnlyFailedCalls(why_text)
        raise CostError(f"the cost record cannot be brought up to date: {why_text}")


def _only_failed() -> re.Pattern[str]:
    """`cost.ONLY_FAILED_CALLS` as a pattern: its fixed words, any count and days in its fields."""
    day = r"\d{4}-\d\d-\d\d"
    marked = cost.ONLY_FAILED_CALLS.format(count="QQCOUNTQQ", s="QQSQQ", first="QQFIRSTQQ", last="QQLASTQQ")
    pattern = re.escape(marked).replace("QQCOUNTQQ", r"\d+").replace("QQSQQ", "s?")
    return re.compile(pattern.replace("QQFIRSTQQ", day).replace("QQLASTQQ", day))


#: The cost command's refusal on a log that holds failed call attempts and no successful call (spec 45).
ONLY_FAILED = _only_failed()


class OnlyFailedCalls(CostError):
    """The cost record cannot be brought up to date because the log holds only failed calls; the
    message is the cost command's own reason (counts and days only)."""


#: One job id in several profiles (a cloned profile keeps its jobs' ids). The token page reads a
#: profile under `profiles/` as a home of its own when --home is that folder, so the note finds the
#: job there once; the home's own profile has no such route.
ONE_ID_SEVERAL_PROFILES = (
    "the id is a job of {n} profiles of this home; for a profile under profiles/, give --home that "
    "profile's own folder"
)


#: `--job` on a home where no profile read holds a job (none in a jobs file, no scheduled run).
NO_JOBS = "this home has no scheduled jobs"
NO_SUCH_ID = "no job of this home has that id: use the id your token page printed"


class NoteError(CostError):
    """The note cannot be written; the message names no job, profile or path."""


class Unwritable(Exception):
    """The one file a command writes cannot be written; carries the error's kind only, never a path.
    Any other `OSError` is a file that cannot be read (build 56, L6b)."""


UNREADABLE = "satis_counter.saved: a file cannot be read ({kind})"


#: Without --to, `note` looks for the job's cut on the pages ending on the change day and the days before
#: it, this many pages in all (build 46): a cut is often recorded a day or more after the page was read.
LOOK_BACK_PAGES = 7


def _home_args(home: Path, to: date | None = None) -> argparse.Namespace:
    from . import where

    argv = ["--home", str(home)] + (["--to", to.isoformat()] if to is not None else [])
    return where.parser().parse_args(argv)


def _page(home: Path, to: date | None = None) -> tuple[Any, dict[str, Any]]:
    """The token page of the home ending on `to` (default today), built as `where` builds it; its window."""
    from . import where

    args = _home_args(home, to)
    try:
        w = where.window(args)
        profiles, w["twice"] = where.read(args, w["start_ts"], w["end_ts"])
        w["board"] = where.read_boards(args, profiles, w["start_ts"], w["end_ts"])
    except where.WhereError as error:
        raise NoteError(str(error)) from None
    return where.Page(profiles, args, w), w


def _find_job(
    home: Path, short_id: str, to: date | None = None, built: tuple[Any, dict[str, Any]] | None = None
) -> tuple[dict[str, Any], str, Any, Any]:
    """The profile and the full id of the one job whose id starts with `short_id`, the page's window
    and its built page (to read its cuts). Looked up as the token page ending on `to` reads the home
    (`built`: that page and its window, already built)."""
    if len(short_id) < 8:
        raise NoteError("--job takes the short id the token page prints (8 characters) or more of the id")
    page, w = built if built is not None else _page(home, to)
    hits: dict[tuple[int, str], dict[str, Any]] = {}
    for p in page.found.read:
        for job_id in {j["id"] for j in page.found.jobs if j["profile"] is p} | set(p["jobs"] or {}):
            if job_id.startswith(short_id):
                hits[(id(p), job_id)] = p
    if not hits:
        read = [id(p) for p in page.found.read]
        if not any(p["jobs"] for p in page.found.read) and not any(
            id(j["profile"]) in read for j in page.found.jobs
        ):
            raise NoteError(NO_JOBS)
        raise NoteError(NO_SUCH_ID)
    if len(hits) > 1 and len({job_id for _pid, job_id in hits}) == 1:
        raise NoteError(ONE_ID_SEVERAL_PROFILES.format(n=len(hits)))
    if len(hits) > 1:
        raise NoteError(f"{len(hits)} jobs of this home have ids that start so; give more of the id")
    ((_pid, job_id), p), = hits.items()  # fmt: skip
    return p, job_id, page, w


def _as_live(found: Any, p: dict[str, Any], live_job: str | None) -> Any:
    """`found` with the page's record of job `live_job` of profile `p` read as live, for the cuts only:
    a shallow copy holding a copy of that job's record; the page itself is not changed. `found` itself
    when `live_job` is None or the page holds no record of the job."""
    if live_job is None or not any(j["id"] == live_job and j["profile"] is p for j in found.jobs):
        return found
    read = copy.copy(found)
    read.jobs = [
        j | {"status": "live"} if j["id"] == live_job and j["profile"] is p else j for j in found.jobs
    ]
    return read


def _forecast(
    page: Any, w: dict[str, Any], p: dict[str, Any], job_id: str, live_job: str | None = None
) -> dict[str, Any] | None:
    """What the token page states for the job when it is one of its cuts, else None. `live_job`: a job
    the person says they stopped on the change day, read as live on this page (it ends on or before it)."""
    from . import where

    page.lines()  # fills the jobs named under the refusals, as the page does
    items = where.cut_items(_as_live(page.found, p, live_job), frozenset(page.named))[: where.CUTS]
    for item in items:
        j = item["job"]
        if j["id"] != job_id or j["profile"] is not p:
            continue
        replay = item["replay"]  # None for a trade
        window = where.CUT_DAYS if replay is None else replay["days"]
        out: dict[str, Any] = {"tokens_a_day": None, "kind": item["kind"], "window_days": window}
        # Build 51: beside the token figures, the same weighed by list price and the share of the home's
        # cost a day. Every reader of a forecast takes these keys as optional (older lines lack them).
        part = item.get("share_of_cost")
        out["share_of_cost"] = None if part is None else round(part, 4)
        if item["saves_a_day"] is None:
            takes, weighed = item["takes_a_day"], item.get("takes_weighted_a_day")
            return out | {
                "basis": "trade",
                "takes_a_day": None if takes is None else round(takes),
                "takes_weighted_a_day": None if weighed is None else round(weighed),
            }
        weighed = item.get("saves_weighted_a_day")
        if where.daily(j, w):
            return out | {
                "tokens_a_day": round(item["saves_a_day"]),
                "weighted_a_day": None if weighed is None else round(weighed),
                "basis": "a_day",
            }
        # The page's own figure a run: what the replay's quiet runs cost, over their number.
        q = replay["only_read"]
        a_run = replay["tokens"] / q if q else None
        weighted_a_run = replay["weighted"] / q if q else None
        return out | {
            "basis": "a_run",
            "tokens_a_run": None if a_run is None else round(a_run),
            "weighted_a_run": None if weighted_a_run is None else round(weighted_a_run),
        }
    return None


#: Build 71 (design answer A37): the page of the day decides; an earlier page's forecast for a job it does
#: not offer today is one the page has withdrawn.
NOT_OFFERED = "No forecast is kept: the page does not offer this job as a cut ({why})."
WHY_NOT = {
    "silent_work": "its silent runs wrote, sent or ran something",
    "not_read": "what its silent runs did cannot be read",
    "too_few": "too few of its runs in the last 14 days",
    "ends_soon": "its instructions name a date in the next 14 days",
    "mostly_fails": "it failed more often than it ran quietly in the last 14 days",
}


def _not_offered(
    page: Any, w: dict[str, Any], p: dict[str, Any], job_id: str, live_job: str | None = None
) -> str | None:
    """Why the page names the job without offering it, as a sentence; None when it does not name it so."""
    from . import where

    spoke: list[dict[str, Any]] = []
    acted: list[dict[str, Any]] = []
    where._cuts(_as_live(page.found, p, live_job), frozenset(page.named), spoke, acted)
    for item in [*spoke, *acted]:
        if item["job"]["id"] == job_id and item["job"]["profile"] is p:
            why = WHY_NOT.get(item.get("reason", ""), "it spoke lately")
            return NOT_OFFERED.format(why=why)
    return None


def _earlier_forecast(
    home: Path, p: dict[str, Any], job_id: str, day: date, live_job: str | None = None
) -> tuple[dict[str, Any] | None, date | None]:
    """The forecast of the latest page before `day` (back to LOOK_BACK_PAGES - 1 days) that names the job
    as a cut, and that page's last day; (None, None) when none does. The job's profile is matched by its
    database, since each page reads the home afresh. `live_job`: as `_forecast` takes it."""
    for back in range(1, LOOK_BACK_PAGES):
        to = day - timedelta(days=back)
        page, w = _page(home, to)
        same = [q for q in page.found.read if q["db"] == p["db"]]
        if not same:
            continue
        forecast = _forecast(page, w, same[0], job_id, live_job)
        if forecast is not None:
            return forecast, to
    return None, None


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


def _db_job_name(p: dict[str, Any], job_id: str) -> tuple[str, bool]:
    """The job's name by the cost record's own rule (`cost.make_runs`: a run's session title before
    " · ", stripped, else "(no name)"), read from the profile's database over the sessions of the job's
    runs; and whether another job's runs carry the same name. For a job the record holds no run of."""
    from . import where_read as rd

    try:
        con = rd.open_ro(p["db"])
        try:
            titles = {
                sid: title
                for sid, title in con.execute("SELECT id, title FROM sessions")
                if isinstance(sid, str) and sid in p["job_of"]
            }
        finally:
            con.close()
    except (OSError, sqlite3.Error):
        raise CostError("the agent's database cannot be read") from None
    names: collections.Counter[str] = collections.Counter()
    elsewhere: set[str] = set()
    for sid, title in titles.items():
        name = (title if isinstance(title, str) else "").split(" · ")[0].strip() or "(no name)"
        if p["job_of"][sid] == job_id:
            names[name] += 1
        else:
            elsewhere.add(name)
    if not names:
        raise NoteError("the cost record holds no run of this job: there is nothing to count it by")
    name = names.most_common(1)[0][0]
    return name, name in elsewhere


def _days_before(folder: Path, name: str, day: date) -> tuple[int, str | None]:
    """How many before days `saved` will count for job `name` changed on `day` (0 when the record holds
    no line of the job), and the words for the days left out at a change of schedule, if any."""
    days = _by_job(folder, {name})[0][name]
    if not days:
        return 0, None
    before, broke = _before_span(days, _coverage(folder), day, BEFORE_DAYS, _gaps(folder))
    return len(before), _break_said(before[0].isoformat(), broke) if broke else None


#: Build 65: why `note` records no forecast though the page named the job as a cut.
NOT_FROM_THE_PAGE = (
    "The page forecast a cut for this job; you say this change is not from the page, so no forecast is "
    "recorded beside it."
)
ANOTHER_CHANGE = (
    "The page's cut for this job was {words}; this change is another one, so no forecast is recorded "
    "beside it."
)
A_TRADE = "The page called this job a trade, not a saving: no forecast."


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
    day: date | None = None, text: str | None = None, to: date | None = None,
) -> tuple[dict[str, Any], list[str]]:  # fmt: skip
    """Record one change: bring the cost record up to date, read the token page's cuts, append the
    line to `<dir>/changes.jsonl`. Returns the line and what to print (at most 8 lines).

    The page read: with `to`, only the page ending on `to`; else the page ending on the change day,
    then the pages ending on each of the days before it, LOOK_BACK_PAGES in all, and the first that
    names the job as a cut gives the forecast. The job itself is found on the first page read."""
    home, folder = Path(home).expanduser(), Path(folder).expanduser()
    if what not in WHATS:
        raise NoteError(f"--what is one of {', '.join(WHATS)}")
    if not home.is_dir():
        raise NoteError("--home is not a folder")
    first = to if to is not None else day  # None: today's page, built as before
    p, job_id, page, w = _find_job(home, short_id, first)
    cost.own_folder(folder)
    failed: str | None = None
    try:
        update_cost(folder, p["db"])
    except OnlyFailedCalls as error:
        # The log holds failed calls only: the record cannot be brought up to date, but the change is
        # still worth its line. The name: the record's when it holds a run of the job, else the database's.
        failed = str(error)
    try:
        name, shared = _job_name(folder, p, job_id)
    except NoteError:
        if failed is None:
            raise
        name, shared = _db_job_name(p, job_id)
    day = day or date.today()
    page_to: date | None = w["end"]
    # "I stopped it on DAY": the job was live before DAY, and every page read ends on or before DAY.
    live_job = job_id if what == "stopped" else None
    forecast = _forecast(page, w, p, job_id, live_job=live_job)
    refused = _not_offered(page, w, p, job_id, live_job) if forecast is None else None
    if forecast is None and to is None and refused is None:
        forecast, page_to = _earlier_forecast(home, p, job_id, day, live_job=live_job)
    if forecast is not None and page_to is not None:
        forecast["page_to"] = page_to.isoformat()
    # Build 65: a forecast stands only beside the change it was made for.
    named, unrecorded = forecast is not None, None
    if forecast is not None and came_from == "elsewhere":
        unrecorded = A_TRADE if forecast.get("basis") == "trade" else NOT_FROM_THE_PAGE
        forecast = None
    elif forecast is not None and _another_change(what, forecast):
        unrecorded = ANOTHER_CHANGE.format(words=CUT_WORDS[forecast["kind"]])
        forecast = None
    # "weights": 2: its forecast weighs a cache read by its model's ratio (build 58; `saved` marks older ones)
    line: dict[str, Any] = {"day": day.isoformat(), "job": name, "what": what, "weights": WEIGHTS_RULE}
    line["from"] = came_from or ("satis" if forecast is not None else "elsewhere")
    if text is not None:
        line["note"] = text
    if forecast is not None:
        line["forecast"] = forecast
    if shared:
        line["shared_name"] = True
    path = folder / "changes.jsonl"
    try:
        fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        with os.fdopen(fd, "a", encoding="utf-8") as changes:
            changes.write(json.dumps(line, sort_keys=True) + "\n")
    except OSError as error:
        raise Unwritable(type(error).__name__) from None
    said = [f"Recorded in changes.jsonl: job {job_id[:8]}, {what}, from {line['from']}, {day.isoformat()}."]
    # Build 53: why it is "elsewhere" when no page read named the job (not when the person said so).
    if unrecorded is not None:
        said.append(unrecorded)
    if refused is not None:
        said.append(refused)
    elif not named and came_from is None and to is None:
        said.append(
            f"No token page ending on {day.isoformat()} or in the {LOOK_BACK_PAGES - 1} days before "
            "named this job as a cut. If you read the page with --to, give the same --to here; "
            "if the cut came from a Satis page, --from satis says so."
        )
    elif not named and came_from is None:
        said.append(f"The token page ending on {to.isoformat()} did not name this job as a cut.")
    if forecast is not None:
        if forecast["basis"] == "a_day":
            said.append(f"The page forecast: at most {_n(forecast['tokens_a_day'])} tokens a day.")
        elif forecast["basis"] == "a_run" and forecast["tokens_a_run"] is not None:
            said.append(f"The page forecast: at most about {_n(forecast['tokens_a_run'])} tokens a run.")
        elif forecast["basis"] == "trade":
            said.append(A_TRADE)
        if page_to is not None and page_to != day:
            said.append(f"The cut was on the token page ending {page_to.isoformat()}.")
        words = CUT_WORDS.get(forecast.get("kind") or "")
        if what == "stopped" and words is not None:  # build 55 (A23)
            sentence = OTHER_CUT.format(words=words)
            said.append(sentence[0].upper() + sentence[1:] + ".")
    if failed is not None:
        said.append(f"The cost cannot be measured until the log holds a successful model call: {failed}.")
        said.append(f"In a week: {week_command(folder, home)}")
        return line, said
    before, left_out = _days_before(folder, name, day)
    days = f"{before} day{'' if before == 1 else 's'}"
    said.append(f"The cost record holds {days} of this job before the change.")
    if left_out is not None:
        said.append(left_out[0].upper() + left_out[1:] + ".")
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
        help="whether a Satis page proposed it (default: satis when this change is the page's cut for the "
        "job); with `elsewhere` no forecast is recorded",
    )  # fmt: skip
    p.add_argument("--day", help="the day of the change, YYYY-MM-DD (default: today)")
    p.add_argument(
        "--to", metavar="DAY",
        help="the last day of the token page you read, YYYY-MM-DD, as you gave it to `where` (default: "
        "the latest page that names the job as a cut, of those ending on the change day and the 6 days "
        "before it)",
    )  # fmt: skip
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
        to = _date(args.to) if args.to is not None else None
        if args.to is not None and to is None:
            raise NoteError("--to is a date like 2026-12-14")
        _line, said = note(
            Path(args.home), Path(args.dir), args.job.strip(), args.what,
            came_from=args.came_from, day=day, text=args.note, to=to,
        )  # fmt: skip
    except CostError as error:
        print(f"satis_counter.saved: {error}", file=sys.stderr)
        return 2
    except Unwritable as error:
        print(f"satis_counter.saved: changes.jsonl cannot be written ({error})", file=sys.stderr)
        return 2
    except OSError as error:
        print(UNREADABLE.format(kind=type(error).__name__), file=sys.stderr)
        return 2
    print("\n".join(said))
    return 0


def _changed_profiles(home: Path, names: set[str]) -> list[dict[str, Any]]:
    """The home's profiles that ran a changed job (by the name the cost record gives)."""
    args = _home_args(home)
    from . import where

    try:
        w = where.window(args)
        profiles, _twice = where.read(args, w["start_ts"], w["end_ts"])
    except where.WhereError as error:
        raise CostError(str(error)) from None
    from . import where_read as rd

    ran_one = []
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
            ran_one.append(p)
    return ran_one


def _states_now(p: dict[str, Any], names: set[str]) -> dict[str, tuple[str, str]]:
    """Build 65: each changed job's status in the profile's jobs file now, and its short id, by the name
    its runs' sessions carry. Of several jobs of one name (counted together): a live one, else the one
    that ran last. A job not in the jobs file is not here."""
    from . import where_read as rd

    jobs, job_of, sessions = p["jobs"] or {}, p["job_of"], p["sessions"]
    try:
        con = rd.open_ro(p["db"])
        try:
            titles = con.execute("SELECT id, title FROM sessions").fetchall()
        finally:
            con.close()
    except (OSError, sqlite3.Error):
        return {}
    best: dict[str, tuple[tuple[bool, float, str], str]] = {}
    for sid, title in titles:
        job_id = job_of.get(sid)
        name = (title if isinstance(title, str) else "").split(" · ")[0].strip() or "(no name)"
        if job_id not in jobs or name not in names:
            continue
        status = jobs[job_id]["status"]
        rank = (status == "live", sessions.get(sid, {}).get("started") or 0.0, job_id)
        if name not in best or rank > best[name][0]:
            best[name] = (rank, status)
    return {name: (status, rank[2][:8]) for name, (rank, status) in best.items()}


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
        "--whole-before",
        action="store_true",
        help="count every before day, also those before a change of schedule the record shows (left out "
        "unless you give this)",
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


def bring_up_to_date(home: Path, folder: Path, changes_file: Path | None) -> dict[str, tuple[str, str]]:
    """`--home`: the cost record in --dir brought up to date from the profile of the changed jobs.
    Returns what that profile's jobs file says of them now (`_states_now`)."""
    names = {c["job"] for c in read_changes(changes_file or folder / "changes.jsonl", home)}
    found = _changed_profiles(home, names)
    if len(found) > 1:
        # several profiles ran a job of that name: the one whose sessions the record already counts
        marks = _record_marks(folder)
        found = [p for p in found if marks and marks & _marks_of(p["db"])]
        if len(found) != 1:
            raise CostError(SEVERAL_PROFILES)
    if not found:
        raise CostError("no profile of --home ran a changed job; the cost record was not brought up to date")
    update_cost(folder, found[0]["db"])
    return _states_now(found[0], names)


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["note"]:
        return note_main(argv[1:])
    args = parser().parse_args(argv)
    home, states = None, None
    try:
        until = _date(args.until) if args.until is not None else None
        if args.until is not None and until is None:
            raise CostError("--until is a date like 2026-12-14")
        if args.home is not None:
            home = Path(args.home).expanduser()
            if not home.is_dir():
                raise CostError("--home is not a folder")
            states = bring_up_to_date(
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
            home=home,
            whole_before=args.whole_before,
            states=states,
        )
        written = None
        if args.write:
            try:
                written = write(Path(args.dir), found)
            except OSError as error:
                raise Unwritable(type(error).__name__) from None
    except CostError as error:
        print(f"satis_counter.saved: {error}", file=sys.stderr)
        return 2
    except Unwritable as error:
        print(f"satis_counter.saved: saved/days.jsonl cannot be written ({error})", file=sys.stderr)
        return 2
    except OSError as error:
        print(UNREADABLE.format(kind=type(error).__name__), file=sys.stderr)
        return 2
    if args.json:
        found["written_lines"] = written
        if not args.with_text:
            found.pop("record_jobs")  # names: with --with-text only
        for job in found["jobs"]:
            job.pop("forecast_recorded", None)  # the page's own: `forecast_tokens_a_day` says null
            job.pop("first_from", None)  # the page's own: `changes[0].from` says it
            job.pop("first_what", None)  # the page's own: `changes[0].what` says it
            job.pop("short_id", None)  # the page's own: for the line on a job no longer live
            name = job.pop("name")
            if args.with_text:
                job["label"] = name
            else:
                job.pop("new_names", None)  # names: with --with-text only (`new_names_count` stays)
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
