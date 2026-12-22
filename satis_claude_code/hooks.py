"""The two hook commands. Every fault ends in exit 0 with nothing printed: the agent goes on.

    python -m satis_claude_code session-start [--lessons-file FILE] [--about-file FILE]
                                              [--agent claude-code] [--max-chars N] [--dir FOLDER]
    python -m satis_claude_code pre-tool --lessons-file FILE [--mode observe|block] [--dir FOLDER]
                                         [--ask-command "CMD ..."] [--timeout SECONDS]

Each reads the hook's JSON on standard input. Neither reads the session's stored file: the agent
writes it late, so the check sees the planned step and the lessons and no history. That is not
the check that was measured on stored sessions (which saw the end of the history), and the log
says so on every line (`"history": false`).

`pre-tool` asks a model only through `--ask-command`: a command of the person's that takes the
prompt on standard input and prints the answer (run without a shell). Without it the hook only
notes, in its log, that a lesson names the tool. `--dir` is a private folder for `checks.jsonl`
(counts, labels, sizes and lesson ids only: never a lesson's text, an argument or a message) and
`state.json` (what
`block` needs to let a repeated step through, and the count that caps the asks in a turn);
without it nothing is written and no model is asked.
`session-start --dir FOLDER` adds one line a session to `starts.jsonl` there: the time, how many
lessons were placed and their ids, and how many of them were learned on another agent (what the
page for several agents, `python -m satis_counter.agents`, reads).
`session-start --about-file FILE` places the person's about file (`satis-about/1`) after the
lessons, in the room the lessons leave under the agent's cap, and the line in `starts.jsonl` gains
`about` (entries placed) and `about_left` (entries left out): "given", as counts.
When lessons wait for the person's decision (at least 3, or one proposed more than 14 days ago),
`session-start` ends with one sentence asking the agent to run `review FILE --sheet` and ask the
person once; at most once in 7 days, by the `nudged` mark of the rows in `starts.jsonl` (without
`--dir` there is no record, and the sentence comes at every start while the rule holds).
"""

from __future__ import annotations

import argparse
import contextlib
import fcntl
import hashlib
import json
import os
import re
import shlex
import subprocess
import sys
import time
from datetime import date
from pathlib import Path
from typing import Any

import satis_lessons
from satis_lesson_check import core

AGENT = "claude-code"
#: The agent places at most 10,000 characters of a session-start hook's output; over that the model
#: gets a file's path and the first 2,000 characters (its hooks page, read 2026-12-13).
START_CAP = 10_000
START_DEFAULT = 9_500
ABOUT_MIN = 300  # under this much room the about block is left out whole (its lead alone is 200)
NO_HISTORY = "(the history is not available to this check)"
TURNS_KEPT = 64
ASK_ANSWER_MAX = 20_000  # characters of the ask command's answer that are read
NUDGE_TAIL = 65_536  # bytes at the end of `starts.jsonl` read for the last start that carried the nudge


def _input() -> dict[str, Any]:
    try:
        value = json.loads(sys.stdin.read())
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _hash(*parts: Any) -> str:
    return hashlib.sha256("\x1f".join(str(p) for p in parts).encode("utf-8")).hexdigest()[:12]


def start_text(lessons_file: str, agent: str = AGENT, max_chars: int = START_DEFAULT) -> str:
    """The block a session start places: kept lessons in `agent`'s scope, whole lessons only, under
    the agent's cap; `""` when there is none (nothing is placed for an empty set)."""
    store = satis_lessons.read(Path(lessons_file).expanduser())
    if not satis_lessons.select(store, agent=agent):
        return ""
    text = satis_lessons.block(store, agent, max(200, min(max_chars, START_CAP - 100)))
    return text if len(text) < START_CAP else ""


def _placed(text: str, lessons_file: str, agent: str) -> tuple[list[int], int]:
    """`(the ids of the lessons in the block, in block order, of them learned on another agent)`:
    ids and a count for the log, never text."""
    ids = list(dict.fromkeys(int(found) for found in re.findall(r"^- \[(\d+)\] ", text, flags=re.MULTILINE)))
    learned = {
        row["id"]: row.get("from") for row in satis_lessons.read(Path(lessons_file).expanduser()).lessons
    }
    return ids, sum(1 for n in ids if learned.get(n) not in (None, agent))


def _last_nudged(folder: str | None) -> date | None:
    """The day of the latest start that carried the sentence about waiting lessons, from the tail of
    `starts.jsonl`; None without `--dir` or without such a row."""
    if not folder:
        return None
    latest = 0.0
    with (
        contextlib.suppress(OSError, ValueError),
        # not through a link, as `_log`: what another file says never changes the answer
        os.fdopen(
            os.open(Path(folder).expanduser() / "starts.jsonl", os.O_RDONLY | os.O_NOFOLLOW), "rb"
        ) as log,
    ):
        log.seek(0, os.SEEK_END)
        log.seek(max(0, log.tell() - NUDGE_TAIL))
        for line in log.read().split(b"\n"):
            with contextlib.suppress(ValueError):
                row = json.loads(line)
                if isinstance(row, dict) and row.get("nudged") and isinstance(row.get("t"), (int, float)):
                    latest = max(latest, float(row["t"]))
    try:
        return date.fromtimestamp(latest) if latest > 0 else None
    except (OverflowError, OSError, ValueError):
        return None


def nudge_text(lessons_file: str, folder: str | None) -> str:
    """The sentence about lessons waiting for the person (`satis_lessons.review.nudge`), or `""`."""
    try:
        from satis_lessons import review

        path = Path(lessons_file).expanduser()
        return review.nudge(path, satis_lessons.read(path), last=_last_nudged(folder))
    except KeyboardInterrupt:
        raise
    except BaseException:
        return ""


def about_text(about_file: str, agent: str, room: int) -> tuple[str, int, int]:
    """`(the about block, entries in it, entries left out for room)` in `room` characters; the
    block is `""` when no entry fits or none is for this agent. Any fault is `("", 0, 0)`: the
    about file can never cost a session its lessons."""
    try:
        from satis_lessons import about

        held = about.read(Path(about_file).expanduser())
        chosen = len(about.select(held, agent=agent))
        if not chosen or room < ABOUT_MIN:
            return "", 0, chosen
        text, shown, left = about.placed(held, agent=agent, max_chars=room)
        return (text, shown, left) if shown and len(text) <= room else ("", 0, chosen)
    except KeyboardInterrupt:
        raise
    except BaseException:
        return "", 0, 0


def _check_command(lessons_file: str) -> str:
    """`check` on the lesson file as a command that runs as printed from any folder (this Python by
    its full path, `PYTHONPATH` set, the file quoted); any fault keeps the old generic text."""
    try:
        from satis_lessons import review

        path = str(Path(lessons_file).expanduser())
        return review.printable(f"{review.command()} check {shlex.quote(path)}")
    except KeyboardInterrupt:
        raise
    except BaseException:
        return "python -m satis_lessons check FILE"


def session_start(args: argparse.Namespace) -> int:
    hook = _input()
    fault = ""
    try:
        text = start_text(args.lessons_file, args.agent, args.max_chars) if args.lessons_file else ""
    except KeyboardInterrupt:
        raise
    except BaseException:
        # A fault in the lesson file does not cost the session the about block, and it is said in
        # one line (never a lesson's text), twice: on standard error, for a person who runs the
        # command by hand (the agent shows that only in its debug view), and as the hook's
        # `systemMessage`, which the agent shows to the person in the session itself.
        fault = (
            "satis_claude_code: no lessons placed: the lesson file could not be read as "
            f"`satis-lessons/1` (try: {_check_command(args.lessons_file)})"
        )
        sys.stderr.write(fault + "\n")
        text = ""
    if text:
        sys.stdout.write(text)
    note = nudge_text(args.lessons_file, args.dir) if args.lessons_file and not fault else ""
    if len(text) + len(note) + 1 > min(args.max_chars, START_CAP - 100):
        note = ""  # the lessons keep their room
    entries = left = 0
    if args.about_file:
        # The lessons come first and keep their room: they are what was counted. The about block
        # gets what is left under the agent's cap, whole entries only.
        room = min(args.max_chars, START_CAP - 100) - len(text) - 1 - (len(note) + 1 if note else 0)
        block, entries, left = about_text(args.about_file, args.agent, room)
        if block and not fault:
            sys.stdout.write(("\n" if text else "") + block)
    else:
        block = ""
    if note:
        sys.stdout.write(("\n" if text or block else "") + note + "\n")
    if fault:
        # One JSON object and nothing else on standard output: the agent reads it as the hook's
        # answer, shows `systemMessage` to the person, and places the about block as before.
        answer: dict[str, Any] = {"systemMessage": fault}
        if block:
            answer["hookSpecificOutput"] = {"hookEventName": "SessionStart", "additionalContext": block}
        sys.stdout.write(json.dumps(answer))
    sys.stdout.flush()
    if args.dir:  # after the block is out: the log can never cost the session its lessons
        ids, other = _placed(text, args.lessons_file, args.agent) if text else ([], 0)
        row: dict[str, Any] = {
            "t": round(time.time(), 3),
            "agent": args.agent,
            "session": core._hashed(hook.get("session_id")),
            "lessons": len(ids),
            "other": other,
        }
        if ids:
            with contextlib.suppress(Exception):
                row.update(core._id_fields("placed_ids", ids))
        if args.about_file:  # counts only, never an entry's text
            row["about"] = entries
            row["about_left"] = left
        if note:
            row["nudged"] = 1
        _log(args.dir, row, "starts.jsonl")
    return 0


# --- The second look before a tool call ----------------------------------------------------------------


class _State:
    """`state.json` in the person's folder, under a lock: per turn, the checks made and the steps
    that pass once without a check. Holds hashes and counts only."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.path = folder / "state.json"

    @contextlib.contextmanager
    def turn(self, key: str) -> Any:
        self.folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        with (self.folder / "state.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            try:
                turns = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                turns = {}
            if not isinstance(turns, dict):
                turns = {}
            turn = turns.pop(key, None)
            if not (
                isinstance(turn, dict)
                and isinstance(turn.get("checks"), int)
                and isinstance(turn.get("pass"), list)
            ):
                turn = {"checks": 0, "pass": []}
            turns[key] = turn  # the turn in use is the newest
            yield turn
            for old in list(turns)[: max(0, len(turns) - TURNS_KEPT)]:
                del turns[old]
            tmp = self.path.with_suffix(".tmp")
            tmp.unlink(missing_ok=True)  # a left-over entry itself, never what a link of that name points to
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as out:
                out.write(json.dumps(turns))
            os.replace(tmp, self.path)


def _ask(command: str, prompt: str, seconds: float) -> str:
    done = subprocess.run(  # noqa: S603 - the person's own command, split here, no shell
        shlex.split(command), input=prompt, capture_output=True, text=True, timeout=seconds, check=True
    )
    return done.stdout[:ASK_ANSWER_MAX]


def _tools_seen(tool_name: str, tool_input: Any) -> dict[str, Any]:
    arguments = tool_input if isinstance(tool_input, dict) else {}
    return {tool_name: {"arguments": {str(k): {"types": [core._json_type(v)]} for k, v in arguments.items()}}}


def check(
    hook: dict[str, Any], args: argparse.Namespace, record: dict[str, Any], started: float
) -> tuple[str, str | None]:
    """`(code for the log, the reason to deny with or None)` for one planned call."""
    tool_name, tool_input = hook.get("tool_name"), hook.get("tool_input")
    if not isinstance(tool_name, str) or not tool_name:
        return "no_tool", None
    record["tool"] = tool_name
    lessons = core.read_lessons(args.lessons_file, agent=args.agent)
    record["lessons"] = len(lessons)
    if not lessons:
        return "no_lessons", None
    if args.gate == "tool" and not core.gate_passes(lessons, tool_name):
        return "gate_skip", None
    if not args.ask_command or not args.dir:
        return "gate_match", None  # no model is asked without the folder that caps the asks a turn
    state = _State(Path(args.dir).expanduser())
    turn_key = _hash(hook.get("session_id"), hook.get("prompt_id"), hook.get("agent_id"))
    planned_key = _hash(*core._call_key(tool_name, tool_input))
    with state.turn(turn_key) as turn:
        if planned_key in turn["pass"]:
            turn["pass"].remove(planned_key)
            return "retry_pass", None
        if turn["checks"] >= args.max_checks_per_turn:
            return "turn_limit", None
        turn["checks"] += 1
    texts = [str(lesson["text"]) for lesson in lessons]
    prompt = core.check_prompt(
        NO_HISTORY, core.proposed_text(tool_name, tool_input), texts, _tools_seen(tool_name, tool_input)
    )
    record["prompt_chars"] = len(prompt)
    with contextlib.suppress(Exception):
        record.update(core._id_fields("lesson_ids", [core._log_id(lesson) for lesson in lessons]))
    left = args.timeout - (time.monotonic() - started)
    if left <= 0:
        return "timeout", None
    record["asked"] = True  # as the Hermes check: a `timeout` row without it never asked the model
    try:
        answer = _ask(args.ask_command, prompt, left)
    except subprocess.TimeoutExpired:
        return "timeout", None
    except (OSError, ValueError, subprocess.SubprocessError):
        return "model_error", None
    planned = {"tool": tool_name, "arguments": tool_input if isinstance(tool_input, dict) else {}}
    decision, suggested = core.decide(planned, answer)
    if suggested is not None:
        record["suggested"] = "tool" if suggested["tool"] else "plain" if suggested.get("plain") else "reply"
    if decision != "moved" or suggested is None:
        return decision, None
    if args.mode != "block":
        return "moved_observe", None
    # Only the stopped call, taken again unchanged, runs unchecked; a step the model named does not.
    with state.turn(turn_key) as turn:
        turn["pass"] = sorted(set(turn["pass"]) | {planned_key})
    return "moved_block", core.block_message(texts)


def _log(folder: str | None, row: dict[str, Any], name: str = "checks.jsonl") -> None:
    if not folder:
        return
    with contextlib.suppress(OSError, TypeError, ValueError):
        path = Path(folder).expanduser()
        path.mkdir(mode=0o700, parents=True, exist_ok=True)
        log = path / name
        # The folder is ours: a link of this name was made by somebody else, so nothing is written (OSError).
        flags = os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW
        with os.fdopen(os.open(log, flags, 0o600), "a", encoding="utf-8") as out:
            os.fchmod(out.fileno(), 0o600)
            out.write(json.dumps(row, sort_keys=True) + "\n")


def pre_tool(args: argparse.Namespace) -> int:
    if args.mode == "off":
        return 0
    started = time.monotonic()
    hook = _input()
    record: dict[str, Any] = {
        "agent": args.agent,
        "history": False,
        "session": core._hashed(hook.get("session_id")),
        "helper": bool(hook.get("agent_id")),
    }
    reason: str | None = None
    try:
        code, reason = check(hook, args, record, started)
    except KeyboardInterrupt:
        raise
    except BaseException:
        code, reason = "internal_error", None
    record["seconds"] = round(time.monotonic() - started, 3)
    _log(args.dir, {"t": round(time.time(), 3), "code": code, "mode": args.mode, **record})
    if reason is not None:
        answer = {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                "permissionDecisionReason": reason,
            }
        }
        sys.stdout.write(json.dumps(answer, ensure_ascii=False) + "\n")
    return 0


class _Quiet(argparse.ArgumentParser):
    def error(self, message: str) -> Any:  # a mistyped hook command must not stop the agent either
        raise SystemExit(0)


def main(argv: list[str] | None = None) -> int:
    parser = _Quiet(prog="satis_claude_code", add_help=False)
    commands = parser.add_subparsers(dest="command", required=True, parser_class=_Quiet)
    start = commands.add_parser("session-start", add_help=False)
    start.add_argument("--lessons-file")
    start.add_argument("--about-file")
    start.add_argument("--agent", default=AGENT)
    start.add_argument("--max-chars", type=int, default=START_DEFAULT)
    start.add_argument("--dir")
    tool = commands.add_parser("pre-tool", add_help=False)
    tool.add_argument("--lessons-file", required=True)
    tool.add_argument("--agent", default=AGENT)
    tool.add_argument("--mode", choices=core.MODES, default="observe")
    tool.add_argument("--gate", choices=core.GATES, default="tool")
    tool.add_argument("--dir")
    tool.add_argument("--ask-command")
    tool.add_argument("--timeout", type=float, default=core.DEFAULT_TIMEOUT)
    tool.add_argument("--max-checks-per-turn", type=int, default=3)
    args = parser.parse_args(argv)
    if not core._LABEL.match(args.agent):
        return 0
    if args.command == "session-start" and not (args.lessons_file or args.about_file):
        return 0
    try:
        return session_start(args) if args.command == "session-start" else pre_tool(args)
    except KeyboardInterrupt:
        raise
    except BaseException:
        return 0
