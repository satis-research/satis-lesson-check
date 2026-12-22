"""A sample of the page "Where the tokens went" on made-up data, before you point it at your agent.

    python3.12 -m satis_counter.where --sample [--with-text] [--ask N]
    python3.12 -m satis_counter.where --sample --share

It writes a small made-up Hermes home into a temporary folder (two agents that do not exist: chats, a
task board, a sub-agent, scheduled jobs, a plan that refuses calls), runs the real page on it, prints
the page and removes the folder. No model is called, no agent is read, nothing is kept. Every number
on the page is invented; the page's shape and wording are what it prints on your own agents, because
the same code prints it. `Profile` builds one made-up profile; the tests build their homes with it.

`sample-where.txt` beside the README is this command's output, written by the add-on's build.
"""

from __future__ import annotations

import sys

if __name__ == "__main__" and sys.version_info < (3, 11):
    sys.stderr.write(
        "satis_counter.where_sample: not run: Python %d.%d; this command needs 3.11 or later "  # noqa: UP031
        "(run it as `/full/path/to/pythonX.Y -m satis_counter.where_sample ...` with a newer Python)\n"
        % sys.version_info[:2]
    )
    sys.exit(2)

import contextlib
import json
import sqlite3
import tempfile
from collections.abc import Iterator
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from . import started

#: The made-up days: 2026-12-01 to 2026-12-10. A past day, so the page's "now" is the end of that day
#: and never the real clock: the file is stable.
TO = date(2026, 12, 10)
DAYS = 10
#: The word in every made-up title, model, error and prompt (the tests use PRIVATE).
WORD = "made-up"
HEADER = (
    "A SAMPLE ON MADE-UP DATA. No agent and no person is behind these numbers: they were invented\n"
    "to show the page, they are not a result. Printed by `python3.12 -m satis_counter.where --sample`\n"
    "with the page's own code, on two made-up agents in a folder it removes again.\n"
)


def header() -> str:
    """The lines above the page; its command in the form this page was started by, whole on its line."""
    if not started.by_entry_point():
        return HEADER
    own = "`python3.12 -m satis_counter.where --sample`\n"
    return HEADER.replace(own, f"\n  {started.command('where', '--sample')}\n").replace(" \n", "\n")


def _at(day: int, hour: int, minute: int = 0) -> float:
    """A local time on a made-up day of December 2026: the page then reads the same in every time zone."""
    return datetime(2026, 12, day, hour, minute).timestamp()


#: The page's "now": the end of TO's day.
END = datetime(2026, 12, 11).timestamp()


class Profile:
    """One made-up profile of a Hermes home."""

    def __init__(self, folder: Path, word: str = "PRIVATE", calls: bool = False, job_titles: bool = False):
        """`calls` (default off): `write` also logs a successful `API call #N:` line for each model call
        the database records for a session (its own usage rows, not the auxiliary ones), as Hermes
        logs them and `cost` reads them. Off, the log holds only the refused calls. `job_titles` (default
        off; with `calls` only): a scheduled run's session is titled "<job name> · run N"."""
        self.folder = folder
        self.word = word
        self.calls = calls
        self.job_titles = calls and job_titles
        self.sessions, self.usage, self.admissions, self.replies = [], [], [], []
        self.jobs, self.fires, self.log = [], [], []
        self.runs = {}  # a scheduled run's session id: (job id, n)
        self.messages = []
        self.called = []  # (session id, the stored `tool_calls` of one row of the model)
        self.audit = True

    def session(self, sid, source, t, plan="plan-a", parent=None, totals=(0, 0, 0, 0), created=None):
        """One session row; `created` is its `created_source` (NULL unless given), as Hermes stores it."""
        title, model = f"{self.word}-TITLE", f"{self.word}-MODEL"
        self.sessions.append(
            (sid, source, parent, t, plan, title, model, *totals, created, f"{self.word}-PROMPT-HASH")
        )

    def use(self, sid, task, plan, inp, cr, cw, out, last, first=None, calls=1):
        first = last if first is None else first
        self.usage.append((sid, f"{self.word}-MODEL", plan, task, calls, inp, out, cr, cw, 7, first, last))

    def chat(self, sid, source, t, plan, tokens, task="", talk=True):
        """A session with one usage row of `tokens`: a tenth fresh input, the rest cache reads. With
        `talk` (the default) it also holds a short made-up exchange with a person, who corrects the
        agent once, so a nightly review has a night to read; `talk=False` writes no message."""
        self.session(sid, source, t, plan)
        self.use(sid, task, plan, tokens // 10, tokens - tokens // 10, 0, 0, t)
        if talk:
            w = self.word
            for k, (role, text) in enumerate(
                (
                    ("user", f"{w}-CHAT tidy the notes folder"),
                    ("assistant", f"{w}-CHAT reading the notes folder now"),
                    ("user", f"{w}-CHAT no: never touch the notes, use the archive"),
                    ("assistant", f"{w}-CHAT sorry, I will use the archive"),
                )
            ):
                self.messages.append((sid, role, text, t + 10 * (k + 1)))

    def job(self, job_id, *, name=None, prompt=None, enabled=True, state="scheduled",
            kind="interval", script=None, no_agent=False):  # fmt: skip
        prompt = f"{self.word}-PROMPT look around" if prompt is None else prompt
        self.jobs.append(
            {
                "id": job_id, "name": name if name is not None else prompt[:50].strip(), "prompt": prompt,
                "enabled": enabled, "state": state, "schedule": {"kind": kind, "display": "x"},
                "script": script, "no_agent": no_agent, "monitor_script": None, "monitor_url": None,
            }
        )  # fmt: skip

    def fire(self, job_id, t, tokens, outcome, n, plan="plan-a", reply=None, model="large-model-1",
             tools=("read_file",), took_ms=1):  # fmt: skip
        """One scheduled run: its session, admission row, usage row, one row of the model that calls
        `tools` (None: no such row) and its line in the per-fire file, whose time is `t` and whose length
        is `took_ms`."""
        sid = f"cron-{job_id}-{n}"
        self.session(sid, "cron", t, plan)
        self.runs[sid] = (job_id, n)
        self.admissions.append((f"cron:{job_id}:{n:04x}", "cron-owner", sid))
        self.use(sid, "", plan, tokens // 10, tokens - tokens // 5, tokens // 10, 0, t)
        self.fires.append(
            {
                "ts": datetime.fromtimestamp(t, UTC).strftime("%Y-%m-%dT%H:%M:%S.000Z"),
                "job_id": job_id, "fire_id": f"{n:032x}", "prompt_tokens": tokens, "completion_tokens": 0,
                "total_tokens": tokens, "response_silent": outcome == "silent", "deliver_target": "x",
                "model": model, "duration_ms": took_ms,
                "error": f"{self.word}-ERROR" if outcome == "failed" else None,
            }
        )  # fmt: skip
        if tools is not None:
            self.call_tools(sid, *tools)
        if reply is not None:
            self.replies.append((sid, reply))
        return sid

    def call_tools(self, sid, *names):
        """One stored row of the model in session `sid` that calls these tools, as Hermes stores it."""
        given = json.dumps({"path": f"{self.word}-ARGUMENT"})
        calls = [
            {"id": f"call-{k}", "type": "function", "function": {"name": name, "arguments": given}}
            for k, name in enumerate(names)
        ]
        self.called.append((sid, json.dumps(calls)))

    def refusal(self, t, plan, attempts=(1, 2, 3), thread="t:1", session=None):
        """One refused call: as the harness logs it, a line for each attempt (three by default). The
        session tag is `session`, or one per thread; "" writes no tag."""
        tag = session if session is not None else f"s-{thread}"
        tagged = f" [{tag}]" if tag else ""
        for k, n in enumerate(attempts):
            stamp = datetime.fromtimestamp(t + k).strftime("%Y-%m-%d %H:%M:%S")
            self.log.append(
                f"{stamp},123 WARNING{tagged} agent.conversation_loop: API call failed (attempt {n}/3) "
                f"error_type=RateLimitError thread={thread} provider={plan} base_url=https://x "
                f"model={self.word}-MODEL summary=HTTP 429: {self.word} usage limit reached\n"
            )

    def call_lines(self) -> list[str]:
        """The successful call lines for the sessions' own usage rows: one per call the row counts, its
        session id in the brackets, timestamps a second apart from the row's first call (inside that
        day), and `in`, `out`, cache read and cache write that add up to the row's numbers."""
        lines, numbered = [], {}
        for sid, model, plan, task, n, inp, out, cr, cw, _r, first, _last in sorted(
            self.usage, key=lambda u: (u[10], u[0])
        ):
            if task or not n:
                continue
            day_end = datetime.combine(datetime.fromtimestamp(first).date(), datetime.max.time()).timestamp()
            for k, (i, o, r, w) in enumerate(zip(*(_split(v, n) for v in (inp, out, cr, cw)), strict=True)):
                numbered[sid] = numbered.get(sid, 0) + 1
                stamp = datetime.fromtimestamp(min(first + k, day_end)).strftime("%Y-%m-%d %H:%M:%S")
                prompt = i + r + w
                lines.append(
                    f"{stamp},111 INFO [{sid}] agent.conversation_loop: API call #{numbered[sid]}: "
                    f"model={model} provider={plan} in={prompt} out={o} total={prompt + o} latency=1.5s "
                    f"cache={r}/{prompt} ({round(100 * r / prompt) if prompt else 0}%) write={w}\n"
                )
        return lines

    def titled(self) -> list[tuple]:
        """The session rows to write. With `job_titles`, a scheduled run's session is titled as Hermes titles
        it, "<job name> · run N", so the cost record names each job; else as `session` wrote it."""
        if not self.job_titles:
            return self.sessions
        names = {job["id"]: job["name"] for job in self.jobs}
        rows = []
        for row in self.sessions:
            job_id, n = self.runs.get(row[0], (None, 0))
            if job_id in names:
                row = (*row[:5], f"{names[job_id]} · run {n}", *row[6:])
            rows.append(row)
        return rows

    def write(self):
        self.folder.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.folder / "state.db")
        db.execute(
            "CREATE TABLE sessions (id TEXT PRIMARY KEY, source TEXT NOT NULL, parent_session_id TEXT, "
            "started_at REAL NOT NULL, billing_provider TEXT, title TEXT, model TEXT, input_tokens INTEGER, "
            "output_tokens INTEGER, cache_read_tokens INTEGER, cache_write_tokens INTEGER, "
            "created_source TEXT, system_prompt_hash TEXT)"
        )
        db.execute("CREATE TABLE system_prompts (hash TEXT PRIMARY KEY, prompt TEXT)")
        db.execute(
            "INSERT INTO system_prompts VALUES (?, ?)",
            (f"{self.word}-PROMPT-HASH", f"{self.word}-SYSTEM-PROMPT You are a helpful agent."),
        )
        db.execute(
            "CREATE TABLE session_model_usage (session_id TEXT, model TEXT, billing_provider TEXT, "
            "task TEXT, "
            "api_call_count INTEGER, input_tokens INTEGER, output_tokens INTEGER, cache_read_tokens INTEGER, "
            "cache_write_tokens INTEGER, reasoning_tokens INTEGER, first_seen REAL, last_seen REAL)"
        )
        db.execute(
            "CREATE TABLE session_admissions (request_id TEXT, principal_id TEXT, target_session_id TEXT)"
        )
        db.execute(
            "CREATE TABLE messages (id INTEGER PRIMARY KEY, session_id TEXT, role TEXT, content TEXT, "
            "tool_calls TEXT, timestamp REAL, compacted INTEGER DEFAULT 0, "
            "_compressed_summary INTEGER DEFAULT 0, display_kind TEXT)"
        )
        db.executemany("INSERT INTO sessions VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", self.titled())
        db.executemany(
            "INSERT INTO session_model_usage VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", self.usage
        )
        db.executemany("INSERT INTO session_admissions VALUES (?, ?, ?)", self.admissions)
        db.executemany(
            "INSERT INTO messages (session_id, role, tool_calls) VALUES (?, 'assistant', ?)", self.called
        )
        db.executemany(
            "INSERT INTO messages (session_id, role, content) VALUES (?, 'assistant', ?)", self.replies
        )
        db.executemany(
            "INSERT INTO messages (session_id, role, content, timestamp) VALUES (?, ?, ?, ?)", self.messages
        )
        db.commit()
        db.close()
        (self.folder / "cron").mkdir(exist_ok=True)
        (self.folder / "cron" / "jobs.json").write_text(json.dumps({"jobs": self.jobs, "updated_at": "x"}))
        if self.audit:
            (self.folder / "cron" / "usage_audit.jsonl").write_text(
                "".join(json.dumps(f) + "\n" for f in self.fires)
            )
        (self.folder / "logs").mkdir(exist_ok=True)
        log = self.log if not self.calls else sorted(self.log + self.call_lines(), key=lambda line: line[:23])
        (self.folder / "logs" / "agent.log").write_text("".join(log))


def _split(total: int, n: int) -> list[int]:
    """`total` in `n` whole parts that add up to it (the first parts one larger when it does not divide)."""
    return [total // n + (k < total % n) for k in range(n)]


def write(home: Path, *, calls: bool = False, job_titles: bool = False) -> None:
    """Write the made-up home: the home's own profile and one more, `sample-bot`. With `calls` (default
    off) each profile's log also holds a successful call line for each model call of its sessions; with
    `job_titles` too, each scheduled run's session is titled "<job name> · run N" as Hermes titles it, so
    the cost record names each job (off, every session keeps its made-up title, as before)."""
    WATCH, BRIEF, DIGEST, ALERT = "8e41d06c5a2f", "3f9c2a7d10b4", "c27b9e3f4d18", "5d0a6b1e92c7"
    LEDGER = "7b2e9d4c81f6"
    main = Profile(home, word=WORD, calls=calls, job_titles=job_titles)
    for day in range(1, 11):
        main.chat(f"chat-{day}", "telegram", _at(day, 19), "plan-a", 400_000)
        main.fire(BRIEF, _at(day, 7), 80_000, "said" if day == 5 else "silent", day,
                  tools=("web_search", "web_extract"))  # fmt: skip
        main.fire(DIGEST, _at(day, 18), 120_000, "said", 100 + day)
        # it says nothing and does its work: it writes a line each day, so it is no cut
        main.fire(LEDGER, _at(day, 21), 20_000, "silent", 200 + day, tools=("read_file", "write_file"))
    main.use("chat-3", "background_review", "plan-a", 30_000, 270_000, 0, 0, _at(3, 19))
    main.chat("board", "kanban", _at(4, 9), "plan-a", 300_000)
    main.chat("helper", "subagent", _at(6, 9), "plan-a", 150_000)
    for day in range(6, 11):
        for hour in range(12):
            main.fire(WATCH, _at(day, 8 + hour), 40_000, "said" if hour == 0 else "silent",
                      1000 + 12 * day + hour, tools=("search_files", "read_file"))  # fmt: skip
    main.job(WATCH, name="inbox-watch", prompt="made-up prompt: look at the inbox")
    main.job(BRIEF, name="morning-brief", prompt="made-up prompt: the morning brief",
             script="made-up-check.py")  # fmt: skip
    main.job(DIGEST, name="news-digest", prompt="made-up prompt: the news digest")
    main.job(LEDGER, name="expense-ledger", prompt="made-up prompt: keep the ledger")
    main.write()
    bot = Profile(home / "profiles" / "sample-bot", word=WORD, calls=calls, job_titles=job_titles)
    for day in range(1, 11):
        bot.chat(f"cli-{day}", "cli", _at(day, 14), "plan-b", 200_000)
    bot.job(ALERT, name="price-alert", prompt="made-up prompt: the price alert")
    for k in range(6):
        bot.fire(ALERT, _at(10, 10 + 2 * k), 30_000, "said", 2000 + k, plan="plan-b")
    for k in range(9):
        bot.refusal(END - 2 * 3600 - 600 * k, "plan-b")
    bot.write()


@contextlib.contextmanager
def _made(with_text: bool) -> Iterator[Any]:
    """The page on the made-up home, which is there only inside the `with`."""
    from . import where

    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp) / "home"
        write(home)
        argv = ["--home", str(home), "--to", TO.isoformat(), "--days", str(DAYS)]
        args = where.parser().parse_args(argv + (["--with-text"] if with_text else []))
        w = where.window(args)
        profiles, w["twice"] = where.read(args, w["start_ts"], w["end_ts"])
        w["board"] = where.read_boards(args, profiles, w["start_ts"], w["end_ts"])
        yield where.Page(profiles, args, w)


def ask(n: int, with_text: bool = False) -> int:
    """`--sample --ask N`: the message for cut `n` of the sample page; its commands name `~/.hermes`."""
    from . import where

    with _made(with_text) as made:
        return where.ask(made, n, "~/.hermes")


def share() -> int:
    """`--sample --share`: the block of numbers for the made-up home, and nothing else."""
    from . import where_share

    with _made(False) as made:
        return where_share.run(made)


def page(with_text: bool = False) -> str:
    """The sample page: the header, then what the page prints on the made-up home."""
    with _made(with_text) as made:
        lines = made.lines()
    return header() + "\n" + "\n".join(lines) + "\n"
