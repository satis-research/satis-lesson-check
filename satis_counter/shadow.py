"""A pre-check in shadow: run a job's pre-check at every tick, write down its verdict, stop no run.

    python3.12 -m satis_counter.shadow wrap --job ID --check FILE [--dir DIR] [--out FILE] [--log FILE]
    python3.12 -m satis_counter.shadow report --log FILE --audit FILE [--job ID] [--days N]
    python3.12 -m satis_counter.shadow starter --kind {command,files,hours} --out FILE [options]

`wrap` writes a small wrapper (`satis_shadow_<name>.py`, standard library only; by default
`<dir>/shadow/satis_shadow_<first 8 of the id>.py`, in the counter's folder, `~/agent-counter`, with its
log beside it). Set as the job's
script, it runs the person's pre-check at every tick, appends one line to the shadow log (`ts`, `job`,
`would_wake`, `reason`, `ms`: never the pre-check's output, a name or a path) and always wakes the
model: it stops no run. `report` sets those verdicts against what the runs did, from the harness's
per-fire file (`cron/usage_audit.jsonl`), and says whether the pre-check would have silenced a run
that said something. Past runs cannot be replayed, so the proof runs forward from the first tick.
It calls no model and uses no network. No path, name or text of a run is printed.
"""

from __future__ import annotations

import sys

if __name__ == "__main__" and sys.version_info < (3, 12):
    # Any Python 3 reads this far, so an old `python3` gets one line and no traceback
    # (everything below needs 3.12 or later).
    sys.stderr.write(
        "satis_counter.shadow: not run: Python %d.%d; this command needs 3.12 or later "  # noqa: UP031
        "(run it as `/full/path/to/pythonX.Y -m satis_counter.shadow ...` with a newer Python)\n"
        % sys.version_info[:2]
    )
    sys.exit(2)

import argparse
import bisect
import collections
import json
import os
import re
import shlex
import textwrap
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from . import cost, starter
from . import where_read as rd

PROG = "satis_counter.shadow"
JOB_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")
OUT_NAME = re.compile(re.escape(rd.SHADOW_PREFIX) + r"[A-Za-z0-9._-]+\.py")
DEFAULT_LOG = "satis_shadow.jsonl"
#: The counter's folder, where the wrapper goes by default (in its `shadow` folder).
DEFAULT_DIR = "~/agent-counter"
REASONS = ("ok", "error", "timeout", "no_verdict")
#: A run pairs with a tick when it starts within this many seconds of it (and before the next tick).
PAIR = 1800
#: The fixed rule: at least this many ticks, and this many paired runs that said something.
MIN_TICKS, MIN_SAID = 20, 3
WIDTH = 100

#: The wrapper. `__JOB__`, `__CHECK__` and `__LOG__` are replaced by `repr()` of the values. It must
#: run on any Python from 3.8 on (the harness's `python3`), so it stays plain.
WRAPPER = """#!/usr/bin/env python3
# satis_counter.shadow wrapper: it stops no run
# Written by `python3.12 -m satis_counter.shadow wrap`. At every tick it runs the job's pre-check, appends
# one line to the shadow log (time, job id, what the pre-check would have done, why, how long it
# took) and then wakes the model anyway. The pre-check's output is never written anywhere.
import json
import os
import signal
import subprocess
import sys
import time

JOB = __JOB__
CHECK = __CHECK__
LOG = __LOG__


def limit():
    try:
        value = float(os.environ.get("SATIS_SHADOW_TEST_TIMEOUT", ""))
    except ValueError:
        return 60.0
    return value if 0 < value < 60 else 60.0


def read_verdict(out):
    lines = [line for line in out.decode("utf-8", "replace").splitlines() if line.strip()]
    if not lines:
        return "no_verdict", True
    try:
        last = json.loads(lines[-1])
    except ValueError:
        return "no_verdict", True
    if isinstance(last, dict) and isinstance(last.get("wakeAgent"), bool):
        return "ok", last["wakeAgent"]
    return "no_verdict", True


def run():
    started = time.time()
    clock = time.monotonic()
    reason, wake = "error", True
    try:
        command = [sys.executable, CHECK] if CHECK.endswith(".py") else [CHECK]
        try:
            child = subprocess.Popen(
                command,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
        except (OSError, ValueError):
            child = None
        if child is not None:
            try:
                out, _err = child.communicate(timeout=limit())
                if child.returncode == 0:
                    reason, wake = read_verdict(out)
            except subprocess.TimeoutExpired:
                reason, wake = "timeout", True
                try:
                    os.killpg(child.pid, signal.SIGKILL)
                except OSError:
                    pass
                child.communicate()
    finally:
        ms = int(round((time.monotonic() - clock) * 1000))
        line = json.dumps(
            {
                "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(started)),
                "job": JOB,
                "would_wake": wake,
                "reason": reason,
                "ms": ms,
            }
        )
        try:
            fd = os.open(LOG, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
            try:
                os.write(fd, (line + "\\n").encode("utf-8"))
            finally:
                os.close(fd)
        except Exception:
            pass


try:
    run()
except BaseException:
    pass
finally:
    try:
        sys.stdout.write('{"wakeAgent": true}\\n')
        sys.stdout.flush()
    except BaseException:
        pass
    sys.exit(0)
"""

WRITTEN = (
    "The shadow wrapper for job {job} is written. At every tick it runs your pre-check, writes down\n"
    "what it would have done and wakes the model anyway: it stops no run.\n"
    "To start, set the job's script to the wrapper's full path (ask your agent to); to stop, set it back.\n"
    "  {wrapper}\n"
    "Later, with the job's cron/usage_audit.jsonl in place of AUDIT_FILE:\n"
    "  python3.12 -m satis_counter.shadow report --log {log} --audit AUDIT_FILE --job {full}\n"
)


class ShadowError(ValueError):
    """A wrong argument or a file that cannot be read: the message says which, never a path."""


# --- wrap ----------------------------------------------------------------------------------------------


def wrapper_text(job: str, check: Path, log: Path) -> str:
    return (
        WRAPPER.replace("__JOB__", repr(job))
        .replace("__CHECK__", repr(str(check)))
        .replace("__LOG__", repr(str(log)))
    )


def wrap(args: argparse.Namespace) -> int:
    if not JOB_ID.fullmatch(args.job or ""):
        raise ShadowError("--job takes a job id (letters, digits, - and _, up to 64)")
    check = Path(args.check).expanduser().resolve()
    if not check.is_file():
        raise ShadowError("--check is not a file")
    if args.out is None:
        # The default: the counter's folder, which stays when the add-on's folder is removed.
        try:
            folder = cost.own_folder(cost.own_folder(Path(args.dir).expanduser()) / "shadow")
        except OSError as error:
            raise ShadowError(f"the shadow folder could not be made ({type(error).__name__})") from None
        out = folder.resolve() / f"{rd.SHADOW_PREFIX}{args.job[:8]}.py"
    else:
        out = Path(args.out).expanduser().resolve()
    if not out.parent.is_dir():
        raise ShadowError("the folder of --out does not exist")
    if not OUT_NAME.fullmatch(out.name):
        raise ShadowError(f"--out must be a file named {rd.SHADOW_PREFIX}<name>.py")
    if out.exists() or out.is_symlink():
        raise ShadowError("--out exists already: choose another name")
    log = Path(args.log).expanduser().resolve() if args.log else out.parent / DEFAULT_LOG
    text = wrapper_text(args.job, check, log)
    try:
        fd = os.open(out, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o755)
        try:
            os.fchmod(fd, 0o755)
            os.write(fd, text.encode("utf-8"))
        finally:
            os.close(fd)
    except FileExistsError:
        raise ShadowError("--out exists already: choose another name") from None
    except OSError as error:
        raise ShadowError(f"the wrapper could not be written ({type(error).__name__})") from None
    # the log is the person's own file, printed on their own screen as the command they will run
    # the wrapper's own path too: the person gave it, and it goes to their own terminal only
    print(
        WRITTEN.format(
            job=args.job[:8], wrapper=shlex.quote(str(out)), log=shlex.quote(str(log)), full=args.job
        ),
        end="",
    )
    return 0


# --- report --------------------------------------------------------------------------------------------


def _when(value: Any) -> float:
    return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()


def _lines(path: Path) -> list[str]:
    """The file's lines; OSError or UnicodeDecodeError when it cannot be read."""
    return path.read_text(encoding="utf-8").splitlines()


def read_log(path: Path) -> tuple[list[dict[str, Any]], int]:
    """The shadow log: ticks `{"t", "job", "would_wake", "reason"}` and how many lines did not read."""
    ticks, skipped = [], 0
    for line in _lines(path):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
            t = _when(row["ts"])
            job, wake, reason = row["job"], row["would_wake"], row["reason"]
            if not (isinstance(job, str) and JOB_ID.fullmatch(job)) or not isinstance(wake, bool):
                raise TypeError
            if reason not in REASONS:
                raise TypeError
        except (ValueError, TypeError, KeyError, AttributeError, OverflowError, RecursionError):
            skipped += 1
            continue
        ticks.append({"t": t, "job": job, "would_wake": wake, "reason": reason})
    return ticks, skipped


def read_audit(path: Path) -> tuple[list[dict[str, Any]], int]:
    """The harness's per-fire file, read as `where_read.read_fires` reads it: runs
    `{"t", "job", "outcome", "tokens"}` and how many lines did not read."""
    runs, skipped = [], 0
    for line in _lines(path):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
            t = _when(row["ts"])
            job, total, error = row["job_id"], row.get("total_tokens"), row.get("error")
            silent = row.get("response_silent", False)
            ok = isinstance(job, str) and job and isinstance(silent, bool)
            ok = ok and (total is None or (isinstance(total, int) and not isinstance(total, bool)))
            if not ok or not (error is None or isinstance(error, str)):
                raise TypeError
        except (ValueError, TypeError, KeyError, AttributeError, OverflowError, RecursionError):
            skipped += 1
            continue
        outcome = "failed" if error is not None else "said nothing" if silent else "said something"
        runs.append({"t": t, "job": job, "outcome": outcome, "tokens": total})
    return runs, skipped


def tally(ticks: list[dict[str, Any]], runs: list[dict[str, Any]]) -> dict[str, Any]:
    """Ticks set against runs, per job: a tick takes the earliest run of its job that starts at or after
    it, within PAIR seconds and before the job's next tick. The counts, over all the ticks given."""
    t: dict[str, Any] = dict.fromkeys(
        (
            "ticks", "paired", "skipped", "said", "said_skipped", "quiet", "quiet_skipped", "failed",
            "failed_skipped", "no_run", "no_tick", "error", "timeout", "no_verdict",
        ),
        0,
    )  # fmt: skip
    t["ticks"] = len(ticks)
    for tick in ticks:
        if tick["reason"] in ("error", "timeout", "no_verdict"):
            t[tick["reason"]] += 1
    by_job: dict[str, list[dict[str, Any]]] = collections.defaultdict(list)
    for tick in ticks:
        by_job[tick["job"]].append(tick)
    runs_of: dict[str, list[dict[str, Any]]] = collections.defaultdict(list)
    for run in runs:
        if run["job"] in by_job:
            runs_of[run["job"]].append(run)
    spent = 0
    for job, mine in by_job.items():
        mine.sort(key=lambda tick: tick["t"])
        theirs = sorted(runs_of.get(job, []), key=lambda run: run["t"])
        starts = [run["t"] for run in theirs]
        taken: set[int] = set()
        for i, tick in enumerate(mine):
            end = tick["t"] + PAIR
            if i + 1 < len(mine):
                end = min(end, mine[i + 1]["t"])
            k = bisect.bisect_left(starts, tick["t"])
            while k < len(theirs) and k in taken:
                k += 1
            if k >= len(theirs) or not starts[k] < end:
                t["no_run"] += 1
                continue
            taken.add(k)
            run, quiet = theirs[k], not tick["would_wake"]
            t["paired"] += 1
            t["skipped"] += quiet
            if quiet:
                spent += run["tokens"] or 0
            kind = {"said something": "said", "said nothing": "quiet", "failed": "failed"}.get(run["outcome"])
            if kind:
                t[kind] += 1
                t[f"{kind}_skipped"] += quiet
        first, last = mine[0]["t"], mine[-1]["t"]
        t["no_tick"] += sum(1 for k, s in enumerate(starts) if k not in taken and first <= s < last + PAIR)
    stamps = [tick["t"] for tick in ticks]
    t["first"] = min(stamps) if stamps else None
    t["last"] = max(stamps) if stamps else None
    t["days"] = max((t["last"] - t["first"]) / 86400, 1.0) if stamps else 1.0
    t["tokens_a_day"] = spent / t["days"]
    return t


def verdict(t: dict[str, Any]) -> str:
    """The fixed rule: too early, do not switch it on, or safe on this record."""
    if t["paired"] < MIN_TICKS or t["said"] < MIN_SAID:
        return f"too early to say (need {MIN_TICKS} ticks and {MIN_SAID} runs that said something)"
    k = t["said_skipped"]
    if k > 0:
        what = "1 run" if k == 1 else f"{k:,} runs"
        return f"do not switch it on: it would have silenced {what} that said something"
    return (
        f"safe on this record: it would have skipped {t['skipped']:,} of {t['paired']:,} runs and none "
        f"of the {t['said']:,} that said something. To switch it on, point the job's script at your "
        "pre-check instead of the wrapper."
    )


def short(x: float) -> str:
    """Tokens in millions with one decimal, or thousands under a million (a copy of `where.short`)."""
    x = round(x)
    if x >= 999_500:
        return f"{x / 1e6:.1f}M"
    if x >= 1_000:
        return f"{round(x / 1000)}k"
    return "0" if x <= 0 else "<1k"


def wrapped(text: str, first: str = "", rest: str = "  ") -> list[str]:
    return textwrap.wrap(
        text,
        width=WIDTH,
        initial_indent=first,
        subsequent_indent=rest,
        break_on_hyphens=False,
        break_long_words=False,
    ) or [first.rstrip()]


def _n(count: int, word: str) -> str:
    return f"{count:,} {word}{'s' * (count != 1)}"


def _day(t: float) -> str:
    return datetime.fromtimestamp(t, UTC).date().isoformat()


def report_lines(
    ticks: list[dict[str, Any]], runs: list[dict[str, Any]], job: str | None = None, days: int | None = None
) -> list[str]:
    if job is not None:
        ticks = [tick for tick in ticks if tick["job"] == job or tick["job"][:8] == job]
    if days is not None and ticks:
        newest = max(tick["t"] for tick in ticks)
        ticks = [tick for tick in ticks if newest - days * 86400 <= tick["t"]]
    if not ticks:
        return ["The shadow log holds no tick for these days."]
    by_job: dict[str, list[dict[str, Any]]] = collections.defaultdict(list)
    for tick in ticks:
        by_job[tick["job"]].append(tick)
    order = sorted(by_job, key=lambda j: (-len(by_job[j]), j))
    first, last = min(tick["t"] for tick in ticks), max(tick["t"] for tick in ticks)
    out = wrapped(
        f"Pre-check in shadow: {_n(len(order), 'job')}, ticks from {_day(first)} to {_day(last)} (UTC)",
        "",
        "  ",
    )
    for j in order:
        t = tally(by_job[j], [run for run in runs if run["job"] == j])
        span = t["last"] - t["first"] if t["first"] is not None else 0.0
        over = "within one day" if span < 86400 else f"over {t['days']:.1f} days"
        out += wrapped(
            f"job {j[:8]}: {_n(t['ticks'], 'tick')} in shadow {over}; {t['paired']:,} paired with a run.",
            "",
            "  ",
        )
        for text in (
            f"Unpaired: {_n(t['no_run'], 'tick')} with no run, {_n(t['no_tick'], 'run')} with no tick. "
            f"Pre-check errors {t['error']:,}, timeouts {t['timeout']:,}, no verdict {t['no_verdict']:,}.",
            f"It would have skipped {t['skipped']:,} of the {t['paired']:,} runs: {t['said_skipped']:,} of "
            f"the {t['said']:,} that said something, {t['quiet_skipped']:,} of the {t['quiet']:,} that said "
            f"nothing, {t['failed_skipped']:,} of the {t['failed']:,} that failed.",
            f"The runs it would have skipped used {short(t['tokens_a_day'])} tokens a day.",
            f"Verdict: {verdict(t)}",
        ):
            out += wrapped(text, "  ", "    ")
    out += wrapped("A count on past ticks, not a promise about future ones.", "", "  ")
    return out


def report(args: argparse.Namespace) -> int:
    if args.job is not None and not JOB_ID.fullmatch(args.job):
        raise ShadowError("--job takes a job id (letters, digits, - and _, up to 64)")
    if args.days is not None and not 1 <= args.days <= 3660:
        raise ShadowError("--days takes a whole number from 1 to 3660")
    log = Path(args.log).expanduser()
    if not log.exists() and not log.is_symlink():
        raise ShadowError("no tick yet: set the job's script to the wrapper first")
    try:
        ticks, bad_ticks = read_log(log)
    except (OSError, UnicodeDecodeError):
        raise ShadowError("the shadow log cannot be read") from None
    try:
        runs, bad_runs = read_audit(Path(args.audit).expanduser())
    except (OSError, UnicodeDecodeError):
        raise ShadowError("the run record cannot be read") from None
    out = report_lines(ticks, runs, args.job, args.days)
    if bad_ticks or bad_runs:
        out.append(f"Lines that did not read: shadow log {bad_ticks:,}, run record {bad_runs:,}.")
    print("\n".join(out))
    return 0


# --- The command ---------------------------------------------------------------------------------------


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog=PROG, description=(__doc__ or "").split("\n\n")[0])
    sub = p.add_subparsers(dest="command", required=True)
    w = sub.add_parser("wrap", help="write a wrapper that runs a pre-check in shadow (it stops no run)")
    w.add_argument("--job", required=True, metavar="ID", help="the job's id")
    w.add_argument("--check", required=True, metavar="FILE", help="your pre-check (a script)")
    w.add_argument(
        "--dir",
        default=DEFAULT_DIR,
        metavar="DIR",
        help=f"the counter's folder (default: {DEFAULT_DIR}); the wrapper goes in its shadow folder, "
        "made readable by you only",
    )
    w.add_argument(
        "--out",
        metavar="FILE",
        help=f"the wrapper to write, named {rd.SHADOW_PREFIX}<name>.py (default: "
        f"DIR/shadow/{rd.SHADOW_PREFIX}<the first 8 characters of --job>.py)",
    )
    w.add_argument("--log", metavar="FILE", help=f"the shadow log (default: {DEFAULT_LOG} beside --out)")
    r = sub.add_parser("report", help="set the shadow log against what the runs did")
    r.add_argument("--log", required=True, metavar="FILE", help="the shadow log the wrapper writes")
    r.add_argument("--audit", required=True, metavar="FILE", help="the job's cron/usage_audit.jsonl")
    r.add_argument("--job", metavar="ID", help="one job: its full id or its first 8 characters")
    r.add_argument("--days", type=int, metavar="N", help="only ticks in the N days up to the newest tick")
    starter.add_parser(sub)
    return p


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    if args.command == "starter":
        return starter.run(args)
    try:
        return wrap(args) if args.command == "wrap" else report(args)
    except ShadowError as error:
        print(f"{PROG}: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
