"""A starter pre-check a person does not have to write.

    python3.12 -m satis_counter.shadow starter --kind command --command TEXT --out FILE [--force]
    python3.12 -m satis_counter.shadow starter --kind files --path FILE_OR_FOLDER [--path ...] --out FILE
    python3.12 -m satis_counter.shadow starter --kind hours --between HH:MM-HH:MM [--tz NAME] --out FILE

It writes one small standard-library Python script that asks before each run of a job "has what this
job looks at changed since its last run?" and prints `{"wakeAgent": false}` only when the answer is
surely no. When in doubt it wakes the model. It calls no model and uses no network. A refusal is one
line and never holds a path or the command.
"""

from __future__ import annotations

import sys

if __name__ == "__main__" and sys.version_info < (3, 12):
    # Any Python 3 reads this far, so an old `python3` gets one line and no traceback
    # (everything below needs 3.12 or later).
    sys.stderr.write(
        "satis_counter.shadow starter: not run: Python %d.%d; this command needs 3.12 or later "  # noqa: UP031
        "(run it as `/full/path/to/pythonX.Y -m satis_counter.starter ...` with a newer Python)\n"
        % sys.version_info[:2]
    )
    sys.exit(2)

import argparse
import os
import re
import shlex
import zoneinfo
from pathlib import Path
from typing import Any

from . import cost, started

PROG = "satis_counter.shadow starter"
KINDS = ("command", "files", "hours")
BETWEEN = re.compile(r"(\d{1,2}):(\d{2})-(\d{1,2}):(\d{2})")
MARKER = re.compile(r"__(?:KIND_WORD|KIND|COMMAND|PATHS|BETWEEN|TZ|STATE|FOLDER)__")

#: The pre-check. Each marker is replaced by `repr()` of its value (`__KIND_WORD__`, in the second
#: line's comment, by the kind itself), all in one pass. It must run on any Python from 3.8 on (the
#: harness's `python3`), so it stays plain.
TEMPLATE = """#!/usr/bin/env python3
# satis_counter starter pre-check (kind: __KIND_WORD__): when in doubt it wakes the model
# Written by `python3.12 -m satis_counter.shadow starter`. Before each run of a job it asks "has what this
# job looks at changed since its last run?". Its last stdout line is {"wakeAgent": false} only when
# the answer is surely no; any doubt wakes the model. On stderr it says why it woke in doubt, never
# the command's output, a file name or a path. The state file beside it keeps a fingerprint (SHA-256)
# and a time, nothing else.
import datetime
import hashlib
import json
import os
import signal
import subprocess
import sys
import time

try:
    import zoneinfo
except Exception:
    zoneinfo = None

KIND = __KIND__
COMMAND = __COMMAND__
PATHS = __PATHS__
BETWEEN = __BETWEEN__
TZ = __TZ__
STATE = __STATE__
FOLDER = __FOLDER__
MAX_ENTRIES = 5000
DEPTH = 3


class Doubt(Exception):
    pass


def limit():
    try:
        value = float(os.environ.get("SATIS_STARTER_TEST_TIMEOUT", ""))
    except ValueError:
        return 30.0
    return value if 0 < value < 30 else 30.0


def command_fingerprint():
    try:
        child = subprocess.Popen(
            ["/bin/sh", "-c", COMMAND],
            cwd=FOLDER,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except (OSError, ValueError):
        raise Doubt("the command failed")
    try:
        out, _err = child.communicate(timeout=limit())
    except subprocess.TimeoutExpired:
        try:
            os.killpg(child.pid, signal.SIGKILL)
        except OSError:
            pass
        child.communicate()
        raise Doubt("the command took over 30 seconds")
    if child.returncode != 0:
        raise Doubt("the command failed")
    return hashlib.sha256(out).hexdigest()


def is_folder(st):
    return (st.st_mode & 0o170000) == 0o040000


def is_link(st):
    return (st.st_mode & 0o170000) == 0o120000


def files_fingerprint():
    lines = []

    def add(path, st, *more):
        # which file it is and when its entry changed too: another file moved to this name can have the
        # size and the time of the one before
        line = [path] + ["%d" % n for n in (st.st_size, st.st_mtime_ns, st.st_ino, st.st_ctime_ns)]
        if is_link(st):
            # A link: also the text it points to, the file reached in the end (it may go through other
            # links) and that file's size and time. One that points to nothing cannot be read.
            end = os.stat(path)
            line += [os.readlink(path), os.path.realpath(path)]
            line += ["%d" % n for n in (end.st_size, end.st_mtime_ns, end.st_ino, end.st_ctime_ns)]
        lines.append("\\0".join(line + list(more)) + "\\n")
        if len(lines) > MAX_ENTRIES:
            raise Doubt("too many entries (over 5,000)")

    def fail(error):
        raise error

    try:
        for top in PATHS:
            # where the path leads: a folder on the way to it may be a link that is moved
            add(top, os.lstat(top), os.path.realpath(top))
            if not is_folder(os.stat(top)):
                continue
            for here, folders, files in os.walk(top, onerror=fail, followlinks=False):
                rel = os.path.relpath(here, top)
                depth = 0 if rel == "." else rel.count(os.sep) + 1
                for name in folders + files:
                    path = os.path.join(here, name)
                    add(path, os.lstat(path))
                if depth + 1 >= DEPTH:
                    folders[:] = []
    except OSError:
        raise Doubt("a path cannot be read")
    lines.sort()
    return hashlib.sha256("".join(lines).encode("utf-8", "surrogateescape")).hexdigest()


def read_state():
    try:
        with open(STATE, "rb") as handle:
            data = json.loads(handle.read().decode("utf-8"))
    except FileNotFoundError:
        return None, "no earlier run"
    except Exception:
        return None, "the state file cannot be read"
    digest = data.get("hash") if isinstance(data, dict) else None
    if not isinstance(digest, str) or len(digest) != 64:
        return None, "the state file cannot be read"
    return digest, None


def write_state(digest):
    text = json.dumps({"hash": digest, "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())})
    tmp = STATE + ".tmp"
    try:
        os.unlink(tmp)  # a left-over entry itself, never the file a link of that name points to
    except FileNotFoundError:
        pass
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "wb") as handle:
        os.fchmod(fd, 0o600)
        handle.write((text + "\\n").encode("utf-8"))
    os.replace(tmp, STATE)


def minutes(text):
    hours, mins = text.split(":")
    return int(hours) * 60 + int(mins)


def hours_wake():
    raw = os.environ.get("SATIS_STARTER_TEST_NOW")
    if raw is None:
        now = datetime.datetime.now(datetime.timezone.utc)
    else:
        try:
            now = datetime.datetime.fromisoformat(raw)
        except ValueError:
            raise Doubt("the clock for tests cannot be read")
        if now.tzinfo is None or now.utcoffset() is None:
            raise Doubt("the clock for tests cannot be read")
    if TZ is None:
        now = now.astimezone()
    else:
        if zoneinfo is None:
            raise Doubt("unknown time zone")
        try:
            zone = zoneinfo.ZoneInfo(TZ)
        except Exception:
            raise Doubt("unknown time zone")
        now = now.astimezone(zone)
    start, end = (minutes(part) for part in BETWEEN.split("-"))
    at = now.hour * 60 + now.minute
    if start < end:
        return start <= at < end
    return at >= start or at < end


def check():
    if KIND == "hours":
        return hours_wake(), None
    if KIND == "command":
        digest = command_fingerprint()
    else:
        try:
            digest = files_fingerprint()
        except Doubt:
            # The model is woken and sees a path gone or closed. When it is back as it was before, that is
            # a change too: what was seen before the doubt is forgotten, so the next run wakes.
            try:
                os.unlink(STATE)
            except OSError:
                pass
            raise
    old, why = read_state()
    write_state(digest)
    if old is None:
        return True, why
    return digest != old, None


try:
    wake, why = check()
except Doubt as doubt:
    wake, why = True, doubt.args[0]
except BaseException:
    wake, why = True, "an unexpected error"
try:
    if why:
        sys.stderr.write("satis pre-check: woke the model: %s\\n" % why)
        sys.stderr.flush()
except BaseException:
    pass
try:
    sys.stdout.write('{"wakeAgent": true}\\n' if wake is not False else '{"wakeAgent": false}\\n')
    sys.stdout.flush()
except BaseException:
    pass
sys.exit(0)
"""

WHAT = {
    "command": "It wakes the model only when the command's output changed.",
    "files": "It wakes the model only when what it watches changed (names, sizes, times).",
    "hours": "It wakes the model only between {start} and {end} ({zone}).",
}

FIRST = {
    "command": "; the first run always wakes.\n",
    "files": "; the first run always wakes.\n",
    "hours": "; it goes by the clock alone.\n",
}

WRITTEN = (
    "Written: a pre-check of kind {kind}. {what}\n"
    "Next 1, try it by hand: run it twice:\n"
    "  {path}\n"
    'The last line it prints is {{"wakeAgent": true}} or\n'
    '  {{"wakeAgent": false}}{first}'
    "Next 2, run it in shadow beside the job for a while (it stops no run):\n"
    "  {wrap}\n"
    "JOB is the job's full id (ask your agent for it).\n"
)

UNKNOWN_ZONE = "this machine does not know that time zone: the pre-check will wake the model every time here"


class StarterError(ValueError):
    """A refusal: the message says why, never a path or the command."""


def add_parser(subparsers: Any) -> argparse.ArgumentParser:
    s = subparsers.add_parser(
        "starter",
        help="write a starter pre-check (kinds: command, files, hours); when in doubt it wakes the model",
        description=(__doc__ or "").split("\n\n")[0],
    )
    s.add_argument("--kind", required=True, choices=KINDS, help="what the pre-check looks at")
    s.add_argument("--out", required=True, metavar="FILE", help="the pre-check to write")
    s.add_argument(
        "--command",
        dest="shell_command",
        metavar="TEXT",
        help="kind command: the command whose output is watched",
    )
    s.add_argument(
        "--path",
        action="append",
        metavar="FILE_OR_FOLDER",
        help="kind files: a file or folder to watch (more than one allowed)",
    )
    s.add_argument("--between", metavar="HH:MM-HH:MM", help="kind hours: the times it wakes the model")
    s.add_argument("--tz", metavar="NAME", help="kind hours: a time zone (default: this machine's time)")
    s.add_argument("--force", action="store_true", help="replace --out and start afresh")
    return s


def _between(text: str | None) -> tuple[str, str]:
    m = BETWEEN.fullmatch(text or "")
    bad = StarterError("--kind hours needs --between HH:MM-HH:MM")
    if not m:
        raise bad
    h1, m1, h2, m2 = (int(g) for g in m.groups())
    if not (h1 < 24 and h2 < 24 and m1 < 60 and m2 < 60) or (h1, m1) == (h2, m2):
        raise bad
    return f"{h1:02d}:{m1:02d}", f"{h2:02d}:{m2:02d}"


def _known_zone(name: str) -> bool:
    try:
        zoneinfo.ZoneInfo(name)
    except Exception:
        return False
    return True


def script_text(values: dict[str, Any]) -> str:
    """The template with every marker replaced in one pass (a value holding a marker stays as given)."""
    return MARKER.sub(lambda m: values[m.group(0).strip("_")], TEMPLATE)


def _validate(args: argparse.Namespace) -> dict[str, Any]:
    kind = args.kind
    for given, option, owner in (
        (args.shell_command, "--command", "command"),
        (args.path, "--path", "files"),
        (args.between, "--between", "hours"),
        (args.tz, "--tz", "hours"),
    ):
        if given is not None and kind != owner:
            raise StarterError(f"{option} is only for --kind {owner}")
    command, paths, between = None, None, None
    if kind == "command":
        if not (args.shell_command or "").strip():
            raise StarterError("--kind command needs --command")
        command = args.shell_command
    elif kind == "files":
        if not args.path:
            raise StarterError("--kind files needs --path")
        paths = []
        for given in args.path:
            # as given, not resolved: a link that is moved to another file is a change the pre-check sees
            path = Path(given).expanduser().absolute()
            if not os.path.exists(path):
                raise StarterError("--path does not exist")
            paths.append(str(path))
    else:
        between = _between(args.between)
    out = Path(args.out).expanduser().resolve()
    if not out.parent.is_dir():
        raise StarterError("the folder of --out does not exist")
    if (out.exists() or out.is_symlink()) and not args.force:
        raise StarterError("--out exists already: give --force to replace it")
    return {"kind": kind, "command": command, "paths": paths, "between": between, "out": out}


def _write(out: Path, text: str) -> None:
    try:
        # it holds the person's own command and paths: only they can read it (and run it)
        cost.replace_file(Path(f"{out}.tmp"), out, text, mode=0o700)
    except OSError as error:
        raise StarterError(f"the pre-check could not be written ({type(error).__name__})") from None


def starter(args: argparse.Namespace) -> int:
    v = _validate(args)
    out: Path = v["out"]
    state = Path(f"{out}.state")
    between = v["between"]
    text = script_text(
        {
            "KIND_WORD": v["kind"],
            "KIND": repr(v["kind"]),
            "COMMAND": repr(v["command"]),
            "PATHS": repr(v["paths"]),
            "BETWEEN": repr(f"{between[0]}-{between[1]}" if between else None),
            "TZ": repr(args.tz),
            "STATE": repr(str(state)),
            "FOLDER": repr(str(out.parent)),
        }
    )
    # also without --force: the state of a script that was deleted would make the first run skip
    try:
        state.unlink(missing_ok=True)
    except OSError as error:
        raise StarterError(f"the old state could not be removed ({type(error).__name__})") from None
    _write(out, text)
    if args.tz is not None and not _known_zone(args.tz):
        print(f"{PROG}: {UNKNOWN_ZONE}", file=sys.stderr)
    what = WHAT[v["kind"]]
    if between:
        zone = args.tz if args.tz is not None else "this machine's time"
        what = what.format(start=between[0], end=between[1], zone=zone)
    path = shlex.quote(str(out))
    wrap = started.command("shadow", f"wrap --job JOB --check {path}")
    print(WRITTEN.format(kind=v["kind"], what=what, first=FIRST[v["kind"]], path=path, wrap=wrap), end="")
    return 0


def run(args: argparse.Namespace) -> int:
    try:
        return starter(args)
    except StarterError as error:
        print(f"{PROG}: {error}", file=sys.stderr)
        return 2
