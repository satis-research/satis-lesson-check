"""The weekly receipt: one plain page from the files the counter and the check already wrote.

    python3.12 -m satis_counter.receipt --dir ~/agent-counter [--check-log FILE] [--prices FILE]
        [--until 2026-12-14] [--lessons-file FILE [--agent hermes]]
        [--about-file FILE [--starts-log FILE]] [--home ~/.hermes | --state-db FILE]

It reads only: the counter's folder (`--dir`) and, if given, the check's log and your lesson file.
It calls no model and writes nothing; the page goes to standard output. The page holds counts and
dates only, so it can be shared as it is. `--with-text` adds the words of the lessons that came
back: those are your chats' content, so that page is for you.

The week is the `--days` (default 7) whole days before `--until` (default: today, local time); the
same number of days before that is shown beside it. A correction belongs to the day its stretch of
work began. One exception: with no `--until`, on the day of the counter's own first run, today is
counted too (and the page says so), so that the first night's calls are on the page at once.

What the agent itself cost is on the page when `python3.12 -m satis_counter.cost` has written
`<dir>/cost/runs.jsonl`: by class of call, with the mean prompt size per call. `--prices FILE` gives
money (`{"usd_per_million_tokens": {"<model>": {"input": "4", "cache_write": "5", "cache_read":
"0.20", "output": "20"}}, "as_of": "2026-12-12", "source": "the provider's price page"}`; `*` as a
model name prices every model not named); without it the page shows tokens.

`--lessons-file FILE` is the lesson file you own (the counter's `--lessons-file`): the page then
names a lesson that came back by its number in your file and says whether you still keep it, so the
page and the file agree. `--agent` is the label the counter writes under (default `hermes`).

`--about-file FILE` is the file of what you wrote about yourself (`satis-about/1`, the page
`about-format.md`): the page then counts its entries, and, with `--lessons-file`, how many of your
preferences you still had to say. `--starts-log FILE` is a `starts.jsonl` written by an adapter that
places the file at a session's start (the Claude Code hook's `--dir`): the page then says at how
many session starts the agent was given entries. Given is all it says: never that an entry was used.

`--home ~/.hermes` (or `--state-db FILE`, one profile's database) adds five lines of tokens read as
the token page (`python3.12 -m satis_counter.where`) reads them: the count is the agents' own database's,
not the log's, so its total can differ from the cost lines.
"""

from __future__ import annotations

import sys

if __name__ == "__main__" and sys.version_info < (3, 12):
    # Any Python 3 reads this far, so an old `python3` gets one line and no traceback
    # (everything below needs 3.12 or later).
    sys.stderr.write(
        "satis_counter.receipt: not run: Python %d.%d; this command needs 3.12 or later "  # noqa: UP031
        "(run it as `/full/path/to/pythonX.Y -m satis_counter.receipt ...` with a newer Python)\n"
        % sys.version_info[:2]
    )
    sys.exit(2)

import argparse
import itertools
import json
import math
import random
import re
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from . import cost as cost_command
from . import cost_ledger, nightly, review_exam, session_cost, where
from . import where_read as rd

CHARS_PER_TOKEN = 1.8
#: Under this many corrections in a week, the share that came back is a count, not a trend.
ENOUGH = 30
#: The check's log codes: a model was asked.
ASKED = ("same", "moved", "moved_observe", "moved_block", "unreadable", "timeout", "model_error")
FLAGGED = ("moved_observe", "moved_block")
FAILED = ("timeout", "model_error", "internal_error", "unreadable")
#: The alarm compares the two periods only when each has this many reviewed stretches.
MIN_STRETCHES = 5
#: It rings when shuffling the stretches between the periods gives so large a rise at most this often.
ALARM = 0.05
#: Every split is tried up to this many; above it, this many random ones (always the same ones).
SPLITS = 20_000
#: The front page's own `cost` command, which pastes as it is (no path the person gave).
COST_CMD = "`python3.12 -m satis_counter.cost --dir ~/agent-counter --state-db ~/.hermes/state.db`"
#: The same command for a folder counted under the label `claude-code` (the form `claude-code.md` gives).
COST_CMD_CLAUDE_CODE = (
    "`python3.12 -m satis_counter.cost --dir ~/cc-counter --reader claude-code "
    "--projects '~/.claude/projects/*'`"
)


#: What to do about a folder with no finished night (the line under the refusal).
FIRST_NIGHT = (
    "Run the first night after the agent has had a chat with a person. Until then, "
    "`python3.12 -m satis_counter.where` shows where the tokens went."
)


#: The sentence under the refusal for each known way the newest night ended, as `nightly.py` logs it
#: (`nightly review: ...`, the run's last line). Unknown or no log: `FIRST_NIGHT`.
NIGHT_ENDED = {
    "nightly review: " + nightly.NO_CLAUDE: (
        "The last night stopped: the `claude` command was not found (install Claude Code and sign in, or "
        "give --ask-command)."
    ),
    "nightly review: " + nightly.NOTHING_YET: FIRST_NIGHT,
}
#: The sentence for a night whose import stopped, by the log line's fixed prefix (the rest can hold a path).
NIGHT_STOPPED = (
    (
        "import failed (",
        "The last night could not read the agent's database (a table or column this version reads is "
        "missing); counts.log in this folder says which.",
    ),
    ("no agent database at ", "The last night found no agent database: give its path with --state-db."),
)
STAMP = re.compile(r"\d{4}-\d\d-\d\d \d\d:\d\d ")


def first_night(folder: Path) -> str:
    """What to do, after the newest night's ending in the counter's own log, as a fixed sentence: the log
    line itself is never echoed (it can hold a path)."""
    newest = None
    try:
        with open(folder / "counts.log", encoding="utf-8", errors="replace") as f:
            for line in f:
                if found := STAMP.match(line):
                    newest = line[found.end() :].rstrip("\n")
    except OSError:
        return FIRST_NIGHT
    for prefix, says in NIGHT_STOPPED:
        if newest and newest.startswith(prefix):
            return says
    return NIGHT_ENDED.get(newest or "", FIRST_NIGHT)


class ReceiptError(ValueError):
    """The folder is not a counter's folder, or a date cannot be read."""


def _rows(path: Path) -> list[dict[str, Any]]:
    """The file's JSON lines; a missing file is no rows, a line that is not an object is skipped."""
    if not path.is_file():
        return []
    rows = []
    for line in cost_command.file_lines(path):
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


def _group(folder: Path, group: str | None) -> str:
    found = sorted(
        p.name.removesuffix(".review.nights.jsonl") for p in folder.glob("review/*.review.nights.jsonl")
    )
    if group is not None:
        if group not in found:
            raise ReceiptError(f"no review files for `{group}` under {folder.name}/review")
        return group
    if len(found) != 1:
        raise ReceiptError(
            "no review files yet: the counter has not finished a night\n" + first_night(folder)
            if not found
            else "several agents in this folder: name one with --group"
        )
    return found[0]


def _number(value: Any) -> float | None:
    """A number read from a record; NaN and Infinity (which `json` reads) count as missing (build 56), and
    so does one too large to be a count or a time."""
    if not cost_command.number(value) or not abs(value) <= cost_command.MOST_TOKENS:
        return None
    return float(value)


#: A time read from a record, in seconds; None when it is none or of no year from 2000 to 2100.
_when = cost_command.read_time


def _by_number(pair: list[Any]) -> tuple[bool, float, str]:
    """A list of [number, ...] in the order of the numbers; anything else after them."""
    number = _number(pair[0])
    return number is None, number or 0.0, str(pair[0])


def _review(folder: Path, group: str, start: float, end: float, old: float | None = None) -> dict[str, Any]:
    """The nightly review's counts for the stretches of work that began in [start, end).

    `old`: a lesson counts as older than both periods when its stretch began before this time."""
    review = folder / "review"
    nights = _rows(review / f"{group}.review.nights.jsonl")
    answered = {str(row.get("case")) for row in _rows(folder / f"{group}.answers.jsonl")}
    inside = {
        row.get("night")
        for row in nights
        if (began := _when(row.get("start"))) is not None and start <= began < end
    }
    reviewed = {
        row.get("night") for row in nights if row.get("night") in inside and row.get("case") in answered
    }
    corrections = [
        row for row in _rows(review / f"{group}.review.corrections.jsonl") if row.get("night") in reviewed
    ]
    said = [row for row in corrections if row.get("said_no") is not None]
    again = [row for row in corrections if row.get("repeats") is not None or row.get("said_no") is not None]
    counter_again = [row for row in again if row.get("repeats") is not None]

    def per_stretch(rows: list[dict[str, Any]]) -> list[int]:
        counts = dict.fromkeys(reviewed, 0)
        for row in rows:
            counts[row["night"]] += 1
        return sorted(counts.values())

    lessons = _rows(review / f"{group}.review.lessons.jsonl")
    began_at = {row.get("night"): _when(row.get("start")) for row in nights}
    older = {
        row.get("id")
        for row in lessons
        if old is not None and (began := began_at.get(row.get("night"))) is not None and began < old
    }
    # The alarm and the list name the counter's own lessons: a fold into a dropped lesson is left out.
    again_older = [row for row in counter_again if row["repeats"] in older]
    by_lesson: dict[Any, int] = {}
    for row in counter_again:
        by_lesson[row["repeats"]] = by_lesson.get(row["repeats"], 0) + 1
    said_by: dict[Any, int] = {}
    for row in said:
        said_by[row["said_no"]] = said_by.get(row["said_no"], 0) + 1
    return {
        "stretches": len(inside),
        "reviewed": len(reviewed),
        "corrections": len(corrections),
        "again": len(again),
        "per_stretch": per_stretch(corrections),
        "again_per_stretch": per_stretch(again),
        "again_older": len(again_older),
        "again_older_per_stretch": per_stretch(again_older),
        "new_lessons": sum(1 for row in lessons if row.get("night") in reviewed),
        "lessons": len(lessons),
        "came_back": sorted(by_lesson.items(), key=lambda item: (-item[1], str(item[0]))),
        "said_no": len(said),
        "said_no_by": sorted(([number, times] for number, times in said_by.items()), key=_by_number),
        "texts": {row.get("id"): str(row.get("text", "")) for row in lessons},
    }


def _asked(row: dict[str, Any]) -> bool:
    """Whether a line of the check's log is one for which the model was asked. A `timeout` may have ended
    before the prompt was sent (a slow read): it counts when the line says `asked: true`, or, in a line
    with no such field (written before the check wrote it), when it holds `prompt_chars`."""
    if row.get("code") != "timeout":
        return row.get("code") in ASKED
    return row["asked"] is True if "asked" in row else "prompt_chars" in row


def _check(path: Path | None, start: float, end: float) -> dict[str, Any] | None:
    if path is None:
        return None
    rows = [row for row in _rows(path) if (t := _when(row.get("t"))) is not None and start <= t < end]
    codes: dict[str, int] = {}
    for row in rows:
        codes[str(row.get("code"))] = codes.get(str(row.get("code")), 0) + 1
    asked = [row for row in rows if _asked(row)]
    return {
        "seen": len(rows),
        "asked": len(asked),
        "gate": codes.get("gate_skip", 0),
        "no_lessons": codes.get("no_lessons", 0),
        "flagged": sum(codes.get(code, 0) for code in FLAGGED),
        "stopped": codes.get("moved_block", 0),
        "failed": sum(codes.get(code, 0) for code in FAILED),
        "chars": sum(int(_number(row.get("prompt_chars")) or 0) for row in asked),
        "modes": sorted({str(row.get("mode")) for row in rows if row.get("mode")}),
    }


def _usage(folder: Path, start: float, end: float) -> dict[str, int]:
    rows = [
        row
        for row in _rows(folder / "usage.jsonl")
        if (t := _when(row.get("t"))) is not None
        and start <= t < end
        and not cost_command.too_many(*(row.get(key) for key in ("inp", "cread", "cwrite", "out")))
    ]

    def total(*keys: str) -> int:
        return sum(int(_number(row.get(key)) or 0) for row in rows for key in keys)

    return {
        "calls": len(rows),
        "failed": sum(1 for row in rows if row.get("err")),
        "input": total("inp", "cread", "cwrite"),
        "output": total("out"),
        # rows the add-on counted from characters (`--ask-command` reports no token counts)
        "estimated": sum(1 for row in rows if row.get("est") is True),
    }


def _first_run(folder: Path) -> str | None:
    """The day of the add-on's first model call: stretches before it were read from stored history."""
    times = [t for row in _rows(folder / "usage.jsonl") if (t := _when(row.get("t"))) is not None]
    return date.fromtimestamp(min(times)).isoformat() if times else None


def rise(now: list[int], was: list[int]) -> dict[str, Any] | None:
    """Is the count a stretch higher now than before by more than shuffling the stretches gives?

    The stretches of both periods are pooled and split again, every way (or `SPLITS` random ways,
    the same ones each time); `chance` is the share of splits whose rise is at least the one seen.
    None when a period has too few stretches to say anything."""
    if min(len(now), len(was)) < MIN_STRETCHES:
        return None
    pooled, n, m = now + was, len(now), len(was)
    whole = sum(pooled)
    if math.comb(n + m, n) <= SPLITS:
        sums = [sum(part) for part in itertools.combinations(pooled, n)]
    else:
        shuffler = random.Random(0)  # noqa: S311 (a fixed shuffle, so the page is the same each time)
        sums = [sum(shuffler.sample(pooled, n)) for _ in range(SPLITS)]
    sums.sort()
    seen = sum(now)
    # the split that was seen is one of them, so never 0 (random splits can miss it)
    chance = max(sum(1 for value in sums if value >= seen), 1) / len(sums)
    # the smallest sum for "now" that at most ALARM of the splits reach
    rings = None
    for place, value in enumerate(sums):
        if (place == 0 or sums[place - 1] < value) and (len(sums) - place) / len(sums) <= ALARM:
            rings = value
            break
    return {
        "now": seen / n,
        "before": (whole - seen) / m,
        "chance": chance,
        "alarm": chance <= ALARM and seen / n > (whole - seen) / m,
        "in_these_days": seen,
        "in_both": whole,
        "rings_from": rings,
    }


def _main_models(runs: list[dict[str, Any]]) -> dict[str, tuple[str, int, int]]:
    """By class of call: the model with the most calls, its calls, all the class's calls."""
    calls: dict[str, dict[str, int]] = {}
    for run in runs:
        by_model = calls.setdefault(run["class"], {})
        name = run.get("model") or "(not recorded)"
        by_model[name] = by_model.get(name, 0) + int(run.get("calls", 1))
    found = {}
    for kind, by_model in calls.items():
        if sum(by_model.values()):
            name = min(by_model, key=lambda model: (-by_model[model], model))
            found[kind] = (name, by_model[name], sum(by_model.values()))
    return found


def _per(part: int, whole: int) -> str:
    return f"{part / whole:.1f} a stretch" if whole else "no stretch reviewed"


def _distinct(runs: list[dict[str, Any]]) -> int:
    """How many runs these lines are: a scheduled run that changed its model is one line a model, and
    one run. Any other line with a result is a background review, one line each."""
    marks = {run["session"] for run in runs if run["class"] == "scheduled" and run.get("session")}
    return len(marks) + sum(not (run["class"] == "scheduled" and run.get("session")) for run in runs)


def _cost_period(
    runs: list[dict[str, Any]], sheets: dict[str, Any], first: date, end: date
) -> dict[str, Any]:
    """The ledger of the runs whose day is in [first, end): numbers and class names only."""
    inside = [run for run in runs if run["day"] and first.isoformat() <= run["day"] < end.isoformat()]
    found = cost_ledger.report(inside, sheets)
    nothing = found["bought_nothing"]["by_job"]
    # every run of the period whose result the record shows and that called the model, whatever its job
    told = [run for run in inside if run.get("outcome") is not None and run.get("calls", 1) > 0]
    empty = [run for run in told if run["outcome"] == "nothing"]

    def of_job(runs: list[dict[str, Any]], row: dict[str, Any]) -> int:
        named = (row["class"], row["job"])
        return _distinct([r for r in runs if (r["class"], r["job"] or "(no job named)") == named])

    return {
        "total": found["total"],
        "by_class": found["by_class"],
        "not_in_agents_total": {
            "nanousd": found["left_out_of_harness_total"]["nanousd"],
            "tokens": sum(row["tokens"] for row in found["left_out_of_harness_total"]["by_class"]),
            "classes": [row["class"] for row in found["left_out_of_harness_total"]["by_class"]],
        },
        "ended_with_nothing": {
            "nanousd": found["bought_nothing"]["nanousd"],
            "tokens": sum(row["tokens"] for row in nothing),
            "runs": _distinct(empty),
            "runs_with_outcome": _distinct(told),
        },
        "either_nanousd": found["left_out_or_nothing_nanousd"],
        # model names are the owner's setup: shown only with --with-text, never in --json
        "main_models": _main_models(inside),
        # job names are the owner's words: kept apart, shown only with --with-text, never in --json
        "jobs": [
            (f"{row['class']}, {row['job']}", of_job(empty, row), of_job(told, row), row["nanousd"])
            for row in nothing
        ],
    }


def _cost(
    folder: Path, prices: Path | None, until: date, days: int, *, with_text: bool = False
) -> dict[str, Any] | None:
    """The agent's own cost for the two periods, or None when no runs file has been written. A background
    task this page does not know is `other` (`where_read.receipt_class`), its recorded words only
    `with_text`."""
    path = folder / "cost" / "runs.jsonl"
    if not path.is_file():
        return None
    try:
        unread: list[int] = []
        runs = cost_ledger.read_runs(path, unread)
        runs = [run | {"class": rd.receipt_class(run["class"], with_text)} for run in runs]
        sheets, as_of, source = {}, None, None
        if prices is not None:
            sheets, _lifetime = session_cost.read_prices(Path(prices).expanduser())
            sheet = next(iter(sheets.values()))
            as_of, source = sheet.as_of, sheet.source
    except (cost_ledger.CostLedgerError, session_cost.SessionCostError) as error:
        raise ReceiptError(str(error).replace(str(folder), folder.name)) from None
    covered = [run["day"] for run in runs if run["day"]]
    left_out, made = 0, None
    try:  # the cost command's note on what it did not open (a reader of session files writes it)
        noted = json.loads((folder / "cost" / "coverage.json").read_text(encoding="utf-8"))
        left_out = noted.get("helper_files_not_read", 0) if isinstance(noted, dict) else 0
        made = noted.get("made") if isinstance(noted, dict) else None
    except (OSError, ValueError):
        pass
    if isinstance(left_out, bool) or not isinstance(left_out, int):
        left_out = 0
    first = until - timedelta(days=days)
    now = _cost_period(runs, sheets, first, until)
    before = _cost_period(runs, sheets, first - timedelta(days=days), first)
    compared = sorted(set(now["main_models"]) & set(before["main_models"]))
    return {
        "classes_compared": compared,
        "main_model_changed": [
            kind for kind in compared if now["main_models"][kind][0] != before["main_models"][kind][0]
        ],
        "priced": prices is not None,
        "prices_as_of": as_of,
        "prices_source": source,
        "covers_from": min(covered, default=None),
        "covers_to": max(covered, default=None),
        "helper_files_not_read": left_out,
        # lines of the record in no figure here: they do not read, or name no day
        "lines_not_read": len(unread) + sum(not run["day"] for run in runs),
        # the day the cost command last read the log (its `made`): the record ends where the log did then
        "read_on": made[:10] if isinstance(made, str) else None,
        "now": now,
        "before": before,
    }


def _lesson_file(
    folder: Path, group: str, path: Path | None, agent: str, review: dict[str, Any], days: tuple[str, str]
) -> dict[str, Any] | None:
    """The person's own lesson file beside the review's counts: numbers, and `texts` for --with-text.

    A counter's lesson is found in the file by where it was first said (the file's `from_key`), not
    by the counter's number. `again` splits the period's repeats by what the file says of the
    lesson now: kept, retired, replaced, deleted (seen once, the line is gone), or not yet (the
    counter has not brought it in). A file that cannot be read is `{"read": False, "why": ...}`.
    """
    if path is None:
        return None
    try:
        from satis_lessons import store as lessons
    except ImportError:
        return {"read": False, "why": "the `satis_lessons` folder is not beside `satis_counter`"}
    try:
        held = lessons.read(path)
    except lessons.LessonsError as error:
        said = " ".join(str(error).replace(str(Path.home()), "~").split())[:300]
        return {"read": False, "why": said}
    mine = {row["from_key"]: row for row in held.lessons if row.get("from") == agent and "from_key" in row}
    seen = set(held.header.get("seen", {}).get(agent, []))

    def state(row: dict[str, Any] | None) -> str:
        key = lessons.counter_key(row, group) if row is not None else None
        if key is None:
            return "not known"
        if key in mine:
            said = lessons.state_of(mine[key])
            if said == "kept" and not lessons.approved(held, mine[key]):
                return "proposed"  # kept by an earlier version, not by the person
            return said if isinstance(said, str) else "replaced"
        return "deleted" if key in seen else "not yet"

    rows = {row.get("id"): row for row in _rows(folder / "review" / f"{group}.review.lessons.jsonl")}
    again = dict.fromkeys(("kept", "proposed", "retired", "replaced", "deleted", "not yet", "not known"), 0)
    came_back, texts = [], {}
    for number, times in review["came_back"]:
        row = rows.get(number)
        what = state(row)
        again[what] += times
        own = mine.get(lessons.counter_key(row, group)) if row is not None else None
        came_back.append([number, own["id"] if own else None, what, times])
        if own:
            texts[number] = str(own.get("text", ""))
    # A correction folded into a lesson the person dropped names that lesson by its id in the file.
    by_id = {row.get("id"): row for row in held.lessons}
    said_no_retired = 0
    for number, times in review.get("said_no_by", []):
        lesson = by_id.get(number)
        if lesson is None:
            what = "deleted"
        else:
            said = lessons.state_of(lesson)
            if said == "kept" and not lessons.approved(held, lesson):
                said = "proposed"
            what = said if isinstance(said, str) else "replaced"
        again[what] += times
        if what == "retired":
            said_no_retired += times
    dropped_all = len(lessons.said_no(held, agent))
    states = [lessons.state_of(row) for row in held.lessons]
    return {
        "read": True,
        "agent": agent,
        "lessons": len(held.lessons),
        "kept": sum(1 for row in held.lessons if lessons.approved(held, row)),
        "proposed": sum(1 for s in states if s in ("kept", "proposed"))
        - sum(1 for row in held.lessons if lessons.approved(held, row)),
        "retired": sum(1 for s in states if s == "retired"),
        "replaced": sum(1 for s in states if not isinstance(s, str)),
        "by_hand": sum(1 for row in held.lessons if row.get("origin", "written") == "written"),
        "for_agent": len(lessons.select(held, agent)),
        "not_yet": sum(1 for row in rows.values() if state(row) == "not yet"),
        "noted": sum(
            entry.get("n", 1)
            for row in held.lessons
            for entry in row.get("said_again", [])
            if entry.get("agent", row.get("from")) == agent and days[0] <= entry["on"] <= days[1]
        ),
        "again": again,
        "came_back": came_back,
        "said_no_retired": said_no_retired,
        "dropped_all": dropped_all,
        "dropped_left_out": max(0, dropped_all - review_exam.SAID_NO_MAX),
        "texts": texts,
    }


def _about_file(
    path: Path | None, starts: Path | None, lessons_file: Path | None, until: date, days: int
) -> dict[str, Any] | None:
    """The about file's lines for the page: numbers and the lines themselves, never an entry's text.

    The lines are the about module's own (`summary`), over the page's days. A file that cannot be
    read is `{"read": False, "why": ...}`; a lesson file or a start log that cannot be read costs
    only its own line.
    """
    if path is None:
        return None
    try:
        from satis_lessons import about
        from satis_lessons import store as lessons
    except ImportError:
        return {"read": False, "why": "the `satis_lessons` folder is not beside `satis_counter`"}

    def said(error: Exception) -> str:
        return " ".join(str(error).replace(str(Path.home()), "~").split())[:300]

    try:
        held = about.read(path)
    except lessons.LessonsError as error:
        return {"read": False, "why": said(error)}
    last = until - timedelta(days=1)
    first = until - timedelta(days=days)
    notes: list[str] = []
    rows = None
    if lessons_file is not None:
        try:
            rows = lessons.read(lessons_file).lessons
        except lessons.LessonsError:
            notes.append("  Your lesson file could not be read, so nothing is said about corrections.")
    logged = None
    if starts is not None:
        try:
            logged = about.read_starts(starts)
        except lessons.LessonsError as error:
            notes.append(f"  The start log could not be read ({said(error)}): nothing is said about given.")
    lines = about.summary(held, rows, days, last, logged)
    if rows is None and lessons_file is not None:
        lines = [line for line in lines if not line.startswith("  No lesson file was read")]
    return {
        "read": True,
        "counts": about.counts(held, last),
        "given": about.given(logged, first, last) if logged is not None else None,
        "said_anyway": about.said_anyway(held, rows, first.isoformat(), last.isoformat())
        if rows is not None
        else None,
        "lines": lines + notes,
    }


def _about_lines(found: dict[str, Any]) -> list[str]:
    own = found.get("about")
    if not own:
        return []
    if not own["read"]:
        return ["", f"What you wrote about yourself: the file could not be read ({own['why']})."]
    return ["", *own["lines"]]


def _tokens_period(
    homes: list[str] | None, state_dbs: list[str] | None, last: date, days: int
) -> dict[str, Any]:
    args = argparse.Namespace(
        home=homes or None,
        state_db=state_dbs or None,
        runs=None,
        to=last.isoformat(),
        days=days,
        since=None,
        all=False,
        with_text=False,
    )
    w = where.window(args)
    profiles, w["twice"] = where.read(args, w["start_ts"], w["end_ts"])
    found = rd.Found(profiles, args, w)
    with_file = [p for p in found.read if p["fires"] is not None]
    fires = [f for p in with_file for f in p["fires"]]
    return {
        "tokens": found.total,
        "cache_read": found.cached,
        "agents_read": len(found.read),
        "agents_not_read": len(found.bad),
        "no_fire_file": len(found.read) - len(with_file),
        "scheduled_runs": len(fires) if with_file else None,
        "said_nothing": sum(f["outcome"] == "said nothing" for f in fires) if with_file else None,
    }


def _tokens(
    homes: list[str] | None,
    state_dbs: list[str] | None,
    until: date,
    days: int,
    today_partial: bool = False,
) -> dict[str, Any] | None:
    """The token page's count for the period and the one before, from the agents' own database.

    None without a home and a database: `where.read` would then read `~/.hermes` on its own.
    A `where.WhereError` (a ValueError) goes up to `main`, which prints its one line.
    `today_partial`: the period's last day is today, still running; then also `today` alone and, with
    more than one day, the complete days before it (`complete`) and as many days before them.
    """
    if not homes and not state_dbs:
        return None
    last = until - timedelta(days=1)
    got = {
        "now": _tokens_period(homes, state_dbs, last, days),
        "before": _tokens_period(homes, state_dbs, last - timedelta(days=days), days),
    }
    if today_partial:
        got["today"] = _tokens_period(homes, state_dbs, last, 1)
        if days > 1:
            got["complete"] = _tokens_period(homes, state_dbs, last - timedelta(days=1), days - 1)
            got["complete_before"] = _tokens_period(homes, state_dbs, last - timedelta(days=days), days - 1)
    return got


def _placed(
    folder: Path,
    starts_log: Path | None,
    check_log: Path | None,
    lessons_file: Path | None,
    place_sections: int,
    first: date,
    last: date,
) -> dict[str, Any]:
    """The lessons `place` put in the agent's prompt on these days, by `saved`'s own rule (one rule,
    two readers): per session from the start log, else at most the block from the lesson file."""
    from . import saved  # here, not at the top: `saved` imports this module

    if starts_log is None and check_log is not None:
        starts_log = check_log.parent / saved.STARTS_LOG
    days = [day.isoformat() for day in saved._span(first, last)]
    return saved._placed_use(folder, lessons_file, place_sections, days, starts_log)


def _own_total(
    review: dict[str, int], check: dict[str, Any] | None, placed: dict[str, Any]
) -> dict[str, Any]:
    """All the add-on used, counted: the review's tokens, the check's (from characters) and the placed
    lessons' when known; the parts not known are named."""
    check_tokens = round(check["chars"] / CHARS_PER_TOKEN) if check is not None and check["asked"] else 0
    tokens = review["input"] + review["output"] + check_tokens
    if placed["known"]:
        tokens += placed["tokens"]
    return {"tokens": tokens, "not_known": [] if placed["known"] else ["placed"]}


def gather(
    folder: Path,
    *,
    until: date,
    days: int = 7,
    group: str | None = None,
    check_log: Path | None = None,
    prices: Path | None = None,
    lessons_file: Path | None = None,
    agent: str = "hermes",
    about_file: Path | None = None,
    starts_log: Path | None = None,
    homes: list[str] | None = None,
    state_dbs: list[str] | None = None,
    place_sections: int = 1,
    today_partial: bool = False,
    with_text: bool = False,
) -> dict[str, Any]:
    """Everything the page says, as numbers: this week and the same number of days before it.

    `today_partial`: the period ends today (the counter's first day), so the token lines split today
    off. Before the first night (no review file, but a cost record), a reduced found: the cost record
    and the token lines only (`before_first_night`)."""
    folder = Path(folder).expanduser()
    if not folder.is_dir():
        raise ReceiptError("no such folder (give the counter's --dir)")
    if days < 1:
        raise ReceiptError("--days is 1 or more")
    if (
        group is None
        and not any(folder.glob("review/*.review.nights.jsonl"))
        and (folder / "cost" / "runs.jsonl").is_file()
    ):
        got = _tokens(homes, state_dbs, until, days, today_partial)
        return {
            **({"tokens": got} if got is not None else {}),
            "before_first_night": True,
            "agent": agent,
            "from": (until - timedelta(days=days)).isoformat(),
            "to": (until - timedelta(days=1)).isoformat(),
            "days": days,
            "cost": _cost(folder, prices, until, days, with_text=with_text),
        }
    group = _group(folder, group)
    end = datetime.combine(until, datetime.min.time()).timestamp()
    start = datetime.combine(until - timedelta(days=days), datetime.min.time()).timestamp()
    before = datetime.combine(until - timedelta(days=2 * days), datetime.min.time()).timestamp()
    review = _review(folder, group, start, end, before)
    review_before = _review(folder, group, before, start, before)
    own = _about_file(about_file, starts_log, lessons_file, until, days)
    got = _tokens(homes, state_dbs, until, days, today_partial)
    if place_sections not in (1, 2):
        raise ReceiptError("--place-sections is 1 or 2")
    check = _check(check_log, start, end)
    usage = _usage(folder, start, end)
    placed = _placed(
        folder,
        starts_log,
        check_log,
        lessons_file,
        place_sections,
        until - timedelta(days=days),
        until - timedelta(days=1),
    )
    return {
        **({"about": own} if own is not None else {}),
        **({"tokens": got} if got is not None else {}),
        "method": "weekly-receipt-v1",
        "group": group,
        "agent": agent,
        "from": (until - timedelta(days=days)).isoformat(),
        "to": (until - timedelta(days=1)).isoformat(),
        "days": days,
        "review": review,
        "review_before": review_before,
        "rise": {
            "corrections": rise(review["per_stretch"], review_before["per_stretch"]),
            # Only lessons older than both periods: a mistake can come back only once its lesson
            # exists, so counting every lesson would lean toward ringing as lessons pile up.
            "came_back": rise(review["again_older_per_stretch"], review_before["again_older_per_stretch"]),
        },
        "check": check,
        "placed": placed,
        "own_total": _own_total(usage, check, placed),
        "lesson_file": _lesson_file(
            folder,
            group,
            lessons_file,
            agent,
            review,
            ((until - timedelta(days=days)).isoformat(), (until - timedelta(days=1)).isoformat()),
        ),
        "usage": usage,
        "cost": _cost(folder, prices, until, days, with_text=with_text),
        "stopped": (folder / "STOPPED").exists(),
        "first_run": _first_run(folder),
    }


def _share(part: int, whole: int) -> str:
    return f"{part:,} of {whole:,}" + (f" ({round(100 * part / whole)}%)" if whole else "")


def _amount(line: dict[str, Any], priced: bool) -> str:
    if not priced:
        return f"{line['tokens']:,} tokens"
    if line.get("unpriced_runs") and line["unpriced_runs"] == line.get("runs"):
        return f"no price for its model ({line['tokens']:,} tokens)"
    return f"${line['nanousd'] / 1e9:,.2f}"


CLASS_WORDS = {
    "interactive": "the person's chats",
    "session": "a session's own calls (not marked as started by a script)",
    "scripted": "sessions a script started (`claude -p` or the SDK), not typed by a person",
    "scheduled": "jobs the agent runs on a timer",
    "sub-agent": "work the agent handed to another agent",
    "oneshot": "a single command given to the agent outside a chat",
    "auxiliary: background_review": "after a chat, the agent reads it again for its own memory",
    "auxiliary: cache_warm": "the agent re-sends a prompt so the provider's cache does not expire",
    "auxiliary: compression": "the agent shortens a long chat to a summary",
    "auxiliary: title_generation": "the agent names a chat",
    "auxiliary: other": "background tasks this page does not know (names only with --with-text)",
}


HELPERS_LEFT_OUT = (
    "  Too low by the helper agents' calls: {n:,} of their files beside the sessions {were} not read "
    "(`--helper-usage` on the cost command takes their token counts only)."
)


def _class_words(named: set[str]) -> list[str]:
    """What the class names on the page mean, in the order they are defined; none for unknown names."""
    words = [f"{name} = {text}" for name, text in CLASS_WORDS.items() if name in named]
    if not words:
        return []
    lines, line = [], "  The classes: "
    for n, word in enumerate(words):
        piece = word + ("; " if n < len(words) - 1 else ".")
        if len(line) + len(piece) > 100:
            lines.append(line.rstrip())
            line = "  "
        line += piece
    return [*lines, line.rstrip()]


def _cost_cmd(found: dict[str, Any]) -> str:
    """The `cost` command for this receipt's label: Claude Code's reader for `claude-code`, else Hermes's."""
    return COST_CMD_CLAUDE_CODE if found.get("agent", "hermes") == "claude-code" else COST_CMD


def _cost_lines(found: dict[str, Any], *, with_text: bool) -> list[str]:
    cost = found["cost"]
    if cost is None:
        return [
            f"What the agent itself cost: not counted yet; run {_cost_cmd(found)} "
            "(your own folder if it differs)."
        ]
    now, was, priced = cost["now"], cost["before"], cost["priced"]
    days = found["days"]
    head = "What the agent itself cost (from its own record"
    head += (
        f"; prices as of {cost['prices_as_of']}, {cost['prices_source']})"
        if priced
        else "; no --prices given, so tokens)"
    )
    total = now["total"]
    earlier = f"the {days} days before: "
    earlier_from = (date.fromisoformat(found["from"]) - timedelta(days=days)).isoformat()
    if not cost["covers_from"] or cost["covers_from"] >= found["from"]:
        earlier += "not in the cost record"
    else:
        earlier += f"{_amount(was['total'], priced)}, {was['total']['calls']:,} calls"
        if cost["covers_from"] > earlier_from:
            held = (date.fromisoformat(found["from"]) - date.fromisoformat(cost["covers_from"])).days
            earlier += (
                f"; the cost record starts on {cost['covers_from']}, so that is "
                f"{held} of those {days} days, not a like-for-like period"
            )
    what = "all model calls"
    if found.get("tokens"):  # two records on one page: say which one this line counts
        what += f", in the cost record ({_record_source(found)})"
    lines = [
        head,
        f"  {what}: {_amount(total, priced)}, {total['calls']:,} calls   ({earlier})",
    ]
    if priced and total["unpriced_runs"]:
        lines.append(
            f"  {total['unpriced_runs']:,} runs are on a model the price file does not name: in no sum."
        )
    whole = total["nanousd"] if priced else total["tokens"]
    before = {row["class"]: row for row in was["by_class"]}
    if now["by_class"] or was["by_class"]:
        lines.append("  by class of call (share; calls; mean whole prompt per call, and the days before):")
    for row in now["by_class"]:
        part = row["nanousd"] if priced else row["tokens"]
        text = f"    {row['class']}: {_amount(row, priced)}"
        text += f" ({round(100 * part / whole)}%)" if whole and part else ""
        text += f"; {row['calls']:,} call{'' if row['calls'] == 1 else 's'}"
        if row["calls"]:
            text += f"; prompt {row['prompt_tokens'] // row['calls']:,} tokens"
            old = before.get(row["class"])
            if old and old["calls"]:
                text += f" (before: {old['prompt_tokens'] // old['calls']:,})"
        lines.append(text)
    here = {row["class"] for row in now["by_class"]}
    for old in was["by_class"]:
        if old["class"] not in here and old["calls"]:
            lines.append(
                f"    {old['class']}: none in these days (before: {_amount(old, priced)}, "
                f"{old['calls']:,} call{'' if old['calls'] == 1 else 's'})"
            )
    named = {row["class"] for row in now["by_class"]} | {row["class"] for row in was["by_class"]}
    lines += _class_words(named)
    out = now["not_in_agents_total"]
    if out["classes"]:
        lines.append(
            f"  not in the usage total the agent reports for its own sessions (it leaves these calls "
            f"out): {_amount(out, priced)} ({', '.join(out['classes'])})"
        )
    nothing = now["ended_with_nothing"]
    if nothing["runs"]:
        lines.append(
            f"  runs that called the model and ended with nothing to report or save: {nothing['runs']:,} of "
            f"the {nothing['runs_with_outcome']:,} scheduled runs and background reviews in these days "
            f"(the only runs whose result the record shows), {_amount(nothing, priced)}"
        )
        if with_text:
            for job, runs, told, nano in now["jobs"][:10]:
                lines.append(
                    f"    {job}: {runs:,} of {told:,}" + (f", ${nano / 1e9:,.2f}" if priced and nano else "")
                )
    if cost["covers_from"] and cost["covers_from"] > found["from"]:
        lines.append(
            f"  The cost record starts on {cost['covers_from']}: earlier days are not in these lines."
        )
    if cost["covers_to"] and cost["covers_to"] < found["to"]:
        read_on = cost.get("read_on")
        if found.get("record_just_read"):  # `cost`'s own page: it has just read the log to its end
            read_on = read_on or date.fromtimestamp(time.time()).isoformat()
        if read_on and (found.get("record_just_read") or read_on > found["to"]):
            # read after the period's last day: running `cost` again would find no later call
            source = "the session files" if found.get("agent") == "claude-code" else "the log"
            lines.append(
                f"  The cost record ends on {cost['covers_to']}: {source} held no later model call when it "
                f"was read ({read_on})."
            )
        else:
            lines.append(
                f"  The cost record ends on {cost['covers_to']}: run {_cost_cmd(found)} again "
                "(your own folder if it differs)."
            )
    if left := cost["lines_not_read"]:
        lines.append(
            f"  {left:,} line{'' if left == 1 else 's'} of the cost record {'does' if left == 1 else 'do'} "
            f"not read and {'is' if left == 1 else 'are'} in no figure here: the cost is at least this."
        )
    if cost["helper_files_not_read"]:
        lines.append(
            HELPERS_LEFT_OUT.format(
                n=cost["helper_files_not_read"], were="was" if cost["helper_files_not_read"] == 1 else "were"
            )
        )
    if nothing["runs"]:  # the footnote is on the runs that ended with nothing: only when there are some
        lines.append(
            "  A run that ended with nothing still looked at something: its cost is the most a cheaper"
        )
        lines.append("  first look could save, not a saving.")
    return lines


def _record_source(found: dict[str, Any]) -> str:
    """Where the cost record was read from, by the receipt's label."""
    return "from the session files" if found.get("agent") == "claude-code" else "from the log"


def _token_lines(found: dict[str, Any]) -> list[str]:
    """Five lines from the token page's own count. Counts only: no name, path, model or price."""
    got = found.get("tokens")
    if not got:
        return []
    now, was, days = got["now"], got["before"], found["days"]

    def share(period: dict[str, Any]) -> str:
        return f"{round(100 * period['cache_read'] / period['tokens'])}%" if period["tokens"] else "-"

    def change_of(new: dict[str, Any], old: dict[str, Any]) -> str:
        diff = new["tokens"] - old["tokens"]
        return f"{diff:,} more" if diff > 0 else f"{-diff:,} fewer" if diff < 0 else "the same"

    change = change_of(now, was)
    agents = now["agents_read"] + now["agents_not_read"]
    not_read = f"; {now['agents_not_read']} of {agents} agents not read" if now["agents_not_read"] else ""
    if now["scheduled_runs"] is None:
        runs = "  scheduled runs that reached the model: not known (no per-fire file)"
    else:
        runs = (
            f"  scheduled runs that reached the model: {now['scheduled_runs']:,}; "
            f"sent nothing: {now['said_nothing']:,}"
        )
        before = "not known"
        if was["scheduled_runs"] is not None:
            before = f"{was['scheduled_runs']:,}; {was['said_nothing']:,}"
        runs += f"   (before: {before})"
        if now["no_fire_file"]:
            runs += f" (not known for {now['no_fire_file']} agents: no per-fire file)"
    head = "Tokens, from the agents' own database (the token page's count"
    head += "; the cost lines above read the log)" if found.get("cost") is not None else ")"
    cost = found.get("cost")
    # two records on one page: the line says which one it counts
    what = "all tokens, in the agent's database" if cost is not None else "all tokens"
    if "today" in got:  # the counter's first day: today is still running, so it is not compared
        totals = [
            f"  {what}: {now['tokens']:,}, today so far included (partial: {got['today']['tokens']:,})"
            + not_read
        ]
        if "complete" in got:
            done, done_before, n = got["complete"], got["complete_before"], days - 1
            totals.append(
                f"  the {n} complete days before today: {done['tokens']:,}   (the {n} days before them: "
                f"{done_before['tokens']:,}; {change_of(done, done_before)})"
            )
        else:
            totals.append("  no complete day on this page yet to compare (today is partial)")
    else:
        totals = [
            f"  {what}: {now['tokens']:,}   (the {days} days before: {was['tokens']:,}; {change}{not_read})"
        ]
    if (
        cost is not None
        and cost["covers_from"]
        and cost["covers_from"] <= found["from"]
        and cost["covers_to"] >= found["to"]
        and cost["now"]["total"]["tokens"] != now["tokens"]
    ):
        totals.append(
            f"  the cost record above has {cost['now']['total']['tokens']:,} tokens for the same days: the "
            "two count different records"
        )
    return [
        head,
        *totals,
        f"  read from the cache: {share(now)} of them   (before: {share(was)})",
        runs,
        f"  the detail: python3.12 -m satis_counter.where --to {found['to']} --days {days} "
        "(the same --home or --state-db)",
    ]


def _one_in(chance: float) -> str:
    return f"about 1 in {round(1 / chance):,}" if chance < 0.5 else "more often than not"


def _rise_lines(what: str, found: dict[str, Any], counts: tuple[int, int]) -> list[str]:
    if found is None:
        return [
            f"  {what}: too few reviewed stretches to compare ({counts[0]} in these days, {counts[1]} "
            f"before; {MIN_STRETCHES} are needed in each)."
        ]
    lines = [f"  {what}, a reviewed stretch: {found['now']:.1f} (before: {found['before']:.1f})"]
    if found["alarm"]:
        lines.append(
            "    ALARM: a rise this large is rare by chance alone. With the stretches of both periods "
            f"shuffled, it happens {_one_in(found['chance'])} times."
        )
    elif found["rings_from"] is None:
        lines.append("    No alarm, and these counts are too few or too uneven for one to ring at all.")
    else:
        lines.append(
            f"    No alarm. It would ring if {found['rings_from']} or more of the two periods' "
            f"{found['in_both']} had fallen in these days ({found['in_these_days']} did)."
        )
    return lines


def _quality_lines(found: dict[str, Any], *, with_text: bool) -> list[str]:
    lines = ["Did the work stay as good? An alarm, not a proof"]
    cost = found["cost"]
    if cost is None:
        lines.append("  what changed on the agent: not known (no cost record yet, see above)")
    elif not cost["classes_compared"]:
        lines.append(
            "  what changed on the agent: not known (no class of call is in the cost record for both periods)"
        )
    elif not cost["main_model_changed"]:
        lines.append(
            "  what changed on the agent: no class of call changed its most-used model "
            f"({len(cost['classes_compared'])} compared); prompt sizes are in the cost lines above"
        )
    else:
        lines.append(
            "  what changed on the agent: the most-used model"
            + ("" if with_text else " (model names only with --with-text)")
            + ", for"
        )
        for kind in cost["main_model_changed"]:
            name, calls, whole = cost["now"]["main_models"][kind]
            names = f": from {cost['before']['main_models'][kind][0]} to {name}" if with_text else ""
            share = f", {round(100 * calls / whole)}%" if whole else ""
            lines.append(f"    {kind}{names}: {calls:,} of its {whole:,} calls in these days{share}")
    now, was = found["review"], found["review_before"]
    counts = (now["reviewed"], was["reviewed"])
    lines += _rise_lines("corrections", found["rise"]["corrections"], counts)
    lines += _rise_lines(
        "mistakes that came back, of lessons older than both periods", found["rise"]["came_back"], counts
    )
    lines += [
        "  How to read it: the alarm asks one thing, whether the person had to correct the agent more",
        "  often than before, by a rise that chance alone gives at most 1 time in 20. It sees only",
        "  what the person corrected in a chat: not scheduled jobs, not mistakes nobody noticed, and a",
        "  week of easier or shorter chats looks better. For mistakes that came back it counts only",
        "  lessons that existed before both periods (a newer lesson could not yet come back in the",
        "  earlier one), so with a young record it has little to count. There are two tests on the",
        "  page: read every week, it will ring by chance now and then, about once in 10 to 20 weeks",
        "  with nothing changed. Look for an alarm right after a change, or one that repeats.",
        "  No alarm is not proof the work stayed as good; an alarm after a change is a reason to look",
        "  at the change and, if in doubt, to undo it.",
    ]
    return lines


#: What gives an agent its kept lessons, by the label the counter writes under (any other label: Hermes's).
GIVEN_WHEN = {"hermes": "`place` or the check", "claude-code": "the session-start hook"}

#: A lesson that came back and has no line in the person's file: how the page names it.
_GONE = {
    "deleted": "a lesson no longer in your file (deleted, or left out as over 300 characters)",
    "not yet": "a lesson not yet in your file (the counter brings it when run with --lessons-file)",
    "not known": "a lesson the counter cannot place in your file",
}


def _lesson_file_lines(found: dict[str, Any]) -> list[str]:
    own = found.get("lesson_file")
    if own is None:
        return []
    if not own["read"]:
        return ["", f"Your lesson file: not read ({own['why']}). The counts above are the review's own."]
    again, total = own["again"], found["review"]["again"]
    lines = [
        "",
        f"Your lesson file (the one you own and may edit; lessons learned on `{own['agent']}` are "
        "matched to it)",
        f"  lessons in it: {own['lessons']}; kept: {own['kept']}; retired: {own['retired']}; "
        f"replaced by another: {own['replaced']}; typed in by hand: {own['by_hand']}",
        f"  kept lessons for this agent: {own['for_agent']} (given to it only when "
        f"{GIVEN_WHEN.get(own['agent'], GIVEN_WHEN['hermes'])} is on)",
    ]
    if own.get("dropped_left_out"):
        lines.append(
            f"  lessons you dropped: {own['dropped_all']}; the nightly review is shown the "
            f"{review_exam.SAID_NO_MAX} most recently said, so one of the other {own['dropped_left_out']} "
            "said again can be proposed again"
        )
    if own.get("proposed"):
        lines.append(
            f"  proposed by the counter and given to no agent until you keep them: {own['proposed']} "
            "(`python3.12 -m satis_lessons review FILE`)"
        )
    if total:
        rest = [
            f"{again[state]} on {words}"
            for state, words in (
                ("proposed", "lessons waiting for your yes"),
                ("retired", "lessons you retired"),
                ("replaced", "lessons you replaced"),
                ("deleted", "lessons no longer in the file"),
                ("not yet", "lessons not yet in the file"),
                ("not known", "lessons the counter cannot place"),
            )
            if again[state]
        ]
        lines.append(
            f"  of the {total} corrections of a mistake already corrected before: {again['kept']} on "
            "lessons you keep" + "".join(f"; {part}" for part in rest)
        )
        if again["retired"] or again["deleted"]:
            lines += [
                "  (The file says what a lesson is now, not when you dropped it: such a correction may",
                "  have come before or after. The nightly review still holds a lesson you dropped and",
                "  goes on counting it; your file is what the check reads.)",
            ]
        lines.append(
            f"  repeats your file notes for these days: {own['noted']}"
            + (
                " (fewer than the review counted: the file counts a repeat once, when it is first "
                "read, and keeps what you removed removed)"
                if own["noted"] < total
                else ""
            )
        )
    if own["not_yet"]:
        lines.append(
            f"  lessons the review holds that are not yet in your file: {own['not_yet']} (the counter "
            "brings them in on its next night, when it runs with --lessons-file)"
        )
    return lines


def _heading_name(found: dict[str, Any]) -> str:
    """The group, or the label the counter writes under when the group is the default `agent` and the
    label is not the default `hermes` (a Hermes receipt reads as before)."""
    label = found.get("agent", "hermes")
    return label if found["group"] == "agent" and label != "hermes" else found["group"]


def _estimated(usage: dict[str, Any]) -> str:
    """The end of the nightly review's line when some of its token counts were made from characters."""
    some = usage.get("estimated", 0)
    if not some:
        return ""
    if some == usage["calls"]:
        return (
            f" (estimated from characters, {CHARS_PER_TOKEN} a token: --ask-command reports no token counts)"
        )
    return f" ({some} of them estimated from characters, {CHARS_PER_TOKEN} a token)"


def _before_first_night(found: dict[str, Any], *, with_text: bool) -> str:
    """The page for a folder with a cost record and no finished night: the cost section, the token lines."""
    lines = [
        f"Weekly receipt, before the first night: {found['from']} to {found['to']} ({found['days']} days)",
        "Counts and dates only."
        if not with_text
        else "THIS PAGE HOLDS TEXT FROM YOUR CHATS (--with-text). Share the plain page instead.",
        "The lessons part starts after the first night, which needs a model (`claude`, or --ask-command).",
        "",
        *_cost_lines(found, with_text=with_text),
    ]
    if found.get("tokens"):
        lines += ["", *_token_lines(found)]
    return "\n".join(lines)


def describe(found: dict[str, Any], *, with_text: bool = False) -> str:
    if found.get("before_first_night"):
        return _before_first_night(found, with_text=with_text)
    now, was = found["review"], found["review_before"]
    lines = [
        f"Weekly receipt: {_heading_name(found)}, {found['from']} to {found['to']} ({found['days']} days)",
        "Counts and dates only."
        if not with_text
        else "THIS PAGE HOLDS TEXT FROM YOUR CHATS (--with-text). Share the plain page instead.",
        *(
            [
                "The counter first ran today, so today is counted here. From tomorrow the page ends",
                "with the day before it is printed (or the day before --until).",
            ]
            if found.get("today_counted")
            else []
        ),
        "",
        "Words on this page. The agent: the AI agent this add-on is installed on, named "
        f"`{_heading_name(found)}` here.",
        "The person: whoever chats with it. A stretch: one run of chats with no pause over 4 hours.",
        "A correction: a place where the person told the agent it had done or said something wrong.",
        "A lesson: one sentence the nightly review holds from a correction, in a file on the owner's",
        "machine. Came back: a later correction of a mistake a lesson the nightly review holds already",
        "covers, at any time after that lesson was written. All of these are a model's reading of the",
        "chats, once a night; nobody checked them by hand.",
        "",
        "Corrections",
        f"  stretches of work in these days: {now['stretches']}; reviewed so far: {now['reviewed']}"
        + (" (the rest wait for a later night)" if now["reviewed"] < now["stretches"] else ""),
        f"  times the person corrected the agent: {now['corrections']} "
        f"({_per(now['corrections'], now['reviewed'])})   (the {found['days']} days before: "
        f"{was['corrections']} in {was['reviewed']} stretches, {_per(was['corrections'], was['reviewed'])})",
        f"  of them, a mistake already corrected before: {_share(now['again'], now['corrections'])}   "
        f"(before: {_share(was['again'], was['corrections'])})",
        *(
            [
                f"  {n} of them restated a lesson you had dropped and "
                f"{'was' if n == 1 else 'were'} not proposed again."
            ]
            if (n := now.get("said_no", 0))
            else []
        ),
        f"  new lessons written from these days: {now['new_lessons']}; "
        f"lessons the nightly review holds in all, since the start: {now['lessons']}",
    ]
    few = [n for n in (now["corrections"], was["corrections"]) if n < ENOUGH]
    if few:
        lines.append(
            f"  A period here has fewer than {ENOUGH} corrections ({min(few)}): the change between the "
            "two periods is a count, not a trend."
        )
    own = found.get("lesson_file")
    if own and own["read"] and now["came_back"]:
        lines.append(
            "  lessons that came back in these days (its number in your lesson file, what the file "
            "says of it now: how often):"
        )
        for lesson, number, state, times in own["came_back"][:10]:
            text = f"  {own['texts'].get(lesson) or now['texts'].get(lesson, '')}" if with_text else ""
            name = f"lesson {number}, {state}" if number is not None else _GONE[state]
            lines.append(f"    {name}: {times} time{'' if times == 1 else 's'}{text}")
    elif now["came_back"]:
        lines.append("  lessons that came back in these days (its number in the lessons file: how often):")
        for lesson, times in now["came_back"][:10]:
            text = f"  {now['texts'].get(lesson, '')}" if with_text else ""
            lines.append(f"    lesson {lesson}: {times} time{'' if times == 1 else 's'}{text}")
    else:
        lines.append("  lessons that came back in these days: none")
    first = found.get("first_run")
    if first and first > (date.fromisoformat(found["from"]) - timedelta(days=found["days"])).isoformat():
        lines.append(
            f"  The add-on first ran on {first}: stretches before that day were read then, from the "
            "agent's stored chats."
        )
    lines += _lesson_file_lines(found)
    lines += _about_lines(found)
    lines.append("")
    check = found["check"]
    if check is None:
        lines.append(
            "The check before a tool call (it puts the lessons beside a step the agent is about to take"
        )
        lines.append(
            "and can flag or stop it): not switched on, or its log was not given (--check-log FILE)."
        )
    elif not check["seen"]:
        lines.append("The check before a tool call: nothing in its log for these days.")
    else:
        mode = (
            "stopping"
            if check["modes"] == ["block"]
            else "watch-only"
            if check["modes"] == ["observe"]
            else "watch-only and stopping, both"
        )
        per_100 = round(100 * check["asked"] / check["seen"], 1)
        other = check["seen"] - check["asked"] - check["gate"] - check["no_lessons"]
        lines += [
            f"The check before a tool call ({mode})",
            f"  tool calls seen: {check['seen']:,}; "
            f"a model was asked on {check['asked']:,} ({per_100} in 100)",
            f"  not asked: {check['gate']:,} no lesson names the tool, "
            f"{check['no_lessons']:,} no lessons yet, "
            f"{other:,} other",
            f"  flagged as a corrected mistake about to be made again: {check['flagged']:,}"
            + (
                f"; stopped and sent back to the agent: {check['stopped']:,}"
                if check["stopped"]
                else " (nothing was stopped)"
            ),
            f"  asks that failed or could not be read: {check['failed']:,} (the tool call went ahead)",
        ]
    usage = found["usage"]
    lines += [
        "",
        "What the add-on itself used (the model calls it made on these days, whichever days'",
        "stretches they reviewed: the first night reads the stored history in one go, and a stretch",
        "with nothing to review, or already reviewed, costs no call)",
        f"  nightly review: {usage['calls']} model calls ({usage['failed']} failed), "
        f"{usage['input']:,} input tokens, {usage['output']:,} output tokens" + _estimated(usage),
    ]
    if check is not None and check["asked"]:
        lines.append(
            f"  check: {check['asked']:,} asks, {check['chars']:,} prompt characters "
            f"(about {round(check['chars'] / CHARS_PER_TOKEN):,} tokens "
            f"at {CHARS_PER_TOKEN} characters a token)"
        )
    lines += _placed_lines(found)
    lines += ["", *_cost_lines(found, with_text=with_text)]
    if found.get("tokens"):
        lines += ["", *_token_lines(found)]
    lines += ["", *_quality_lines(found, with_text=with_text)]
    if found["stopped"]:
        lines += [
            "",
            "The counter is STOPPED (a file named STOPPED is in its folder; its first line says why).",
        ]
    lines += [
        "",
        "Not on this page: proof that the work stayed as good (a lower cost or a shorter prompt is",
        "not proof of that, and neither is a silent alarm), and whether the check was right when it",
        "flagged a step. A flag is one model's opinion of one step.",
    ]
    return "\n".join(lines)


def _placed_lines(found: dict[str, Any]) -> list[str]:
    """The placed lessons, counted by `saved`'s rule, and the closing line that adds up all the add-on
    used (no claim of a saving). Counts only."""
    placed, total = found["placed"], found["own_total"]
    from . import saved  # here, not at the top: `saved` imports this module

    if not placed["known"]:
        lines = [f"  placed lessons: {saved.uncounted_words('placed', placed)}"]
    elif placed.get("rule") == "per_session" and not placed["sessions"]:
        lines = ["  placed lessons: 0 tokens (no session on these days was given lessons)"]
    elif placed.get("rule") == "per_session":
        lines = [
            f"  placed lessons: about {placed['tokens']:,} tokens (lessons given in {placed['sessions']:,} "
            f"sessions, {placed['calls']:,} model calls of those sessions; mostly read from the cache "
            "after a session's first call)"
        ]
    else:
        lines = [
            f"  placed lessons: at most {placed['tokens']:,} tokens (the block built from your lesson file "
            f"as it is today, {placed['chars']:,} characters, times the agent's {placed['calls']:,} model "
            "calls on these days; fewer if place is off or was off on some days)"
        ]
    close = f"  all the add-on used, counted: about {total['tokens']:,} tokens"
    if total["not_known"]:
        names = {"placed": "the placed lessons"}
        given = [names[key] for key in total["not_known"] if saved.none_counted(found[key])]
        unknown = [names[key] for key in total["not_known"] if not saved.none_counted(found[key])]
        if given:
            close += "; none counted (no file given): " + ", ".join(given)
        if unknown:
            close += "; not known: " + ", ".join(unknown)
    agent = (found.get("tokens") or {}).get("now", {}).get("tokens")
    if agent:
        share = round(100 * total["tokens"] / agent, 1)
        close += f"; that is {share}% of the agent's {agent:,} tokens on the token page"
    return [*lines, close]


def _said_no(found: dict[str, Any]) -> int:
    """`--said-no`: how many corrections the review folded into a lesson the file says was dropped."""
    own = found["lesson_file"]
    if not own["read"]:
        print(f"Your lesson file: not read ({own['why']}).")
        return 2
    n, m, now = own["again"]["retired"], own["said_no_retired"], found["review"]
    print(
        f"In the {found['days']} days from {found['from']} to {found['to']}: {n} of the "
        f"{now['corrections']} corrections in {now['reviewed']} reviewed stretches were folded by the "
        "review into a lesson your file now says you dropped."
    )
    if n:
        print(
            f"  {m} of them the review marked as said again of a lesson you had dropped; the other "
            f"{n - m} were folded into a lesson you dropped at some time (the file does not say when, "
            "so some may have come before you dropped it)."
        )
    return 0


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="satis_counter.receipt", description=(__doc__ or "").split("\n\n")[0])
    p.add_argument("--dir", required=True, help="the counter's folder")
    p.add_argument("--check-log", help="the check's log file (its `log_file` setting)")
    p.add_argument("--prices", help="a price file, for money in the agent's cost lines (else tokens)")
    p.add_argument("--until", help="the day after the last day counted, YYYY-MM-DD (default: today)")
    p.add_argument("--days", type=int, default=7, help="days in the period (default 7)")
    p.add_argument("--group", help="the agent's name, if the folder holds several")
    p.add_argument("--lessons-file", help="the lesson file you own (the counter's --lessons-file)")
    p.add_argument("--agent", default="hermes", help="the label the counter writes under (default hermes)")
    p.add_argument("--about-file", help="what you wrote about yourself (satis-about/1): counts only")
    p.add_argument("--starts-log", help="an adapter's starts.jsonl, for how often the about file was given")
    p.add_argument("--with-text", action="store_true", help="add the words of the lessons that came back")
    p.add_argument("--json", action="store_true", help="the numbers as JSON (never lesson text)")
    p.add_argument(
        "--home",
        action="append",
        help="a Hermes home: adds tokens from the agents' own database, every profile, "
        "as the token page reads them",
    )
    p.add_argument(
        "--state-db", action="append", metavar="FILE", help="one profile's database, for the same lines"
    )
    p.add_argument(
        "--place-sections", type=int, default=1, help="sections the add-on places (its `place_sections`, 1)"
    )
    p.add_argument(
        "--said-no",
        action="store_true",
        help="print only how many corrections the review folded into a lesson you had dropped, over "
        "--days; needs --lessons-file",
    )
    return p


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    if args.said_no and not args.lessons_file:
        print("satis_counter.receipt: --said-no needs --lessons-file", file=sys.stderr)
        return 2
    try:
        today = date.fromtimestamp(time.time())
        until = date.fromisoformat(args.until) if args.until else today
        # The period ends yesterday, so on the day of the counter's first night the page would say
        # "0 model calls" beside a log that says otherwise: that one day, today is counted too.
        first_day = not args.until and _first_run(Path(args.dir).expanduser()) == today.isoformat()
        if first_day:
            until = today + timedelta(days=1)
        found = gather(
            Path(args.dir),
            until=until,
            days=args.days,
            group=args.group,
            check_log=Path(args.check_log).expanduser() if args.check_log else None,
            prices=Path(args.prices) if args.prices else None,
            lessons_file=Path(args.lessons_file).expanduser() if args.lessons_file else None,
            agent=args.agent,
            about_file=Path(args.about_file).expanduser() if args.about_file else None,
            starts_log=Path(args.starts_log).expanduser() if args.starts_log else None,
            homes=args.home,
            state_dbs=args.state_db,
            place_sections=args.place_sections,
            today_partial=first_day,
            with_text=args.with_text,
        )
        if args.said_no and found.get("before_first_night"):
            _group(Path(args.dir).expanduser(), None)  # no night to count: today's refusal
    except (ReceiptError, ValueError) as error:
        print(f"satis_counter.receipt: {error}", file=sys.stderr)
        return 2
    found["today_counted"] = first_day
    if args.said_no:
        return _said_no(found)
    if args.json:
        for period in ("review", "review_before"):
            if period in found:
                found[period] = {key: value for key, value in found[period].items() if key != "texts"}
        if found.get("lesson_file"):
            found["lesson_file"].pop("texts", None)
        if found.get("about"):
            found["about"].pop("lines", None)
        for period in ("now", "before"):
            if found["cost"]:
                del found["cost"][period]["jobs"]
                del found["cost"][period]["main_models"]
        print(json.dumps(found, indent=1, sort_keys=True))
    else:
        print(describe(found, with_text=args.with_text))
    return 0


if __name__ == "__main__":
    sys.exit(main())
