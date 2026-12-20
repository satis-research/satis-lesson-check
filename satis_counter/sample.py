"""A sample of the weekly receipt on made-up data: see the page before you install anything.

    python3.12 -m satis_counter.sample

It writes a made-up counter folder into a temporary folder (three weeks of an agent that does not
exist: stretches of work, corrections, lessons, the check's log in watch-only mode, the add-on's
own token use), runs the real receipt on it, prints the page and removes the folder. No model is
called, no agent is read, nothing is kept. Every number on the page is invented; the page's shape
and wording are what the receipt prints on your own counts, because the same code prints it.

`sample-receipt.txt` beside the README is this command's output, written by the add-on's build.
"""

from __future__ import annotations

import sys

if __name__ == "__main__" and sys.version_info < (3, 12):
    sys.stderr.write(
        "satis_counter.sample: not run: Python %d.%d; this command needs 3.12 or later "  # noqa: UP031
        "(run it as `/full/path/to/pythonX.Y -m satis_counter.sample ...` with a newer Python)\n"
        % sys.version_info[:2]
    )
    sys.exit(2)

import json
import sqlite3
import tempfile
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from . import receipt

#: The made-up weeks end the day before this one.
UNTIL = date(2027, 1, 18)
GROUP = "sample-agent"
HEADER = (
    "A SAMPLE ON MADE-UP DATA. No agent and no person is behind these numbers: they were invented\n"
    "to show the page, they are not a result, and the fall between the two weeks promises nothing.\n"
    "Printed by `python3.12 -m satis_counter.sample` with the receipt's own code.\n"
)
#: One stretch of work: (days before UNTIL, corrections, of them a kept lesson said again: its id).
#: Three weeks: the oldest gives the lessons, the middle is "the 7 days before", the last is the week.
STRETCHES = (
    (20, 2, ()), (19, 1, ()), (18, 2, ()), (17, 0, ()), (16, 1, ()), (15, 1, ()),
    (14, 2, (1,)), (13, 1, ()), (12, 3, (2, 4)), (11, 0, ()), (10, 2, (1,)), (9, 1, ()), (8, 2, (2,)),
    (7, 1, ()), (6, 0, ()), (5, 2, (4,)), (4, 1, ()), (3, 0, ()), (2, 1, ()), (1, 1, ()),
)  # fmt: skip
#: The check's log, by day of the last week: (tool calls no lesson names, asked and not flagged, flagged).
CHECK_DAYS = ((31, 6, 0), (24, 4, 1), (40, 7, 0), (18, 3, 0), (36, 5, 1), (22, 4, 0), (29, 6, 0))


def _at(days_before: int, hour: int, minute: int = 0) -> float:
    """A local time on a made-up day: the page then reads the same in every time zone."""
    day = UNTIL - timedelta(days=days_before)
    return datetime(day.year, day.month, day.day, hour, minute).timestamp()


def _lines(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")


def write(folder: Path) -> Path:
    """Write the made-up counter folder; returns the check's log inside it."""
    nights, answers, corrections, lessons, usage = [], [], [], [], []
    for number, (days_before, corrected, again) in enumerate(STRETCHES, start=1):
        case = f"{GROUP}-{number}"
        nights.append({"night": number, "start": _at(days_before, 10), "case": case})
        answers.append({"case": case})
        for said_again in again:
            corrections.append({"night": number, "repeats": said_again})
        for _ in range(corrected - len(again)):
            lesson = len(lessons) + 1
            corrections.append({"night": number, "repeats": None})
            lessons.append({"id": lesson, "night": number, "text": f"(made-up lesson {lesson})"})
        # the review ran in the night after the stretch
        usage.append({"t": _at(days_before - 1, 3, 30), "inp": 2100, "cread": 16400, "out": 610})
    _lines(folder / "review" / f"{GROUP}.review.nights.jsonl", nights)
    _lines(folder / "review" / f"{GROUP}.review.corrections.jsonl", corrections)
    _lines(folder / "review" / f"{GROUP}.review.lessons.jsonl", lessons)
    _lines(folder / f"{GROUP}.answers.jsonl", answers)
    _lines(folder / "usage.jsonl", usage)
    log = []
    for day, (skipped, same, flagged) in enumerate(CHECK_DAYS):
        codes = ["gate_skip"] * skipped + ["same"] * same + ["moved_observe"] * flagged
        for n, code in enumerate(codes):
            row: dict = {"t": _at(7 - day, 9, n % 60), "code": code, "mode": "observe"}
            if code != "gate_skip":
                row["prompt_chars"] = 5200 + 40 * n
            log.append(row)
    _lines(folder / "check.log.jsonl", log)
    return folder / "check.log.jsonl"


def write_home(home: Path) -> Path:
    """Write a made-up Hermes home for the two weeks before UNTIL: the agent's own database and its
    per-fire file, as the token page reads them. Returns the home."""
    (home / "cron").mkdir(parents=True, exist_ok=True)
    sessions, usage, fires = [], [], []
    n = 0
    for d in range(1, 15):
        sessions.append((f"chat-{d}", "telegram", _at(d, 12)))
        usage.append((f"chat-{d}", "", "sample-plan", 30_000, 4_000, 150_000, 0, _at(d, 12)))
        for k in range(4 if d <= 7 else 12):
            n += 1
            t = _at(d, 6 + k)
            sessions.append((f"cron-{n}", "cron", t))
            usage.append((f"cron-{n}", "", "sample-plan", 5_000, 500, 35_000, 0, t))
            fires.append({
                "ts": datetime.fromtimestamp(t, UTC).strftime("%Y-%m-%dT%H:%M:%S.000Z"),
                "job_id": "0a1b2c3d4e5f",
                "total_tokens": 40500,
                "response_silent": k != 0,
                "model": "sample-model",
                "error": None,
            })  # fmt: skip
    con = sqlite3.connect(home / "state.db")
    try:
        con.execute(
            "CREATE TABLE sessions (id TEXT PRIMARY KEY, source TEXT NOT NULL, started_at REAL NOT NULL)"
        )
        con.execute(
            "CREATE TABLE session_model_usage (session_id TEXT, task TEXT, billing_provider TEXT, "
            "input_tokens INTEGER, output_tokens INTEGER, cache_read_tokens INTEGER, "
            "cache_write_tokens INTEGER, last_seen REAL)"
        )
        con.executemany("INSERT INTO sessions VALUES (?, ?, ?)", sessions)
        con.executemany("INSERT INTO session_model_usage VALUES (?, ?, ?, ?, ?, ?, ?, ?)", usage)
        con.commit()
    finally:
        con.close()
    _lines(home / "cron" / "usage_audit.jsonl", fires)
    return home


def page() -> str:
    """The sample page: the header, then what the receipt prints on the made-up folder."""
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp) / "agent-counter"
        found = receipt.gather(
            folder, until=UNTIL, check_log=write(folder), homes=[str(write_home(Path(tmp) / "home"))]
        )
    return HEADER + "\n" + receipt.describe(found) + "\n"


def main() -> int:
    sys.stdout.write(page())
    return 0


if __name__ == "__main__":
    sys.exit(main())
