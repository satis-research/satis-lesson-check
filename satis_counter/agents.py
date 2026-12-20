"""One page for several agents: a line per agent, each with how it was counted.

    python3.12 -m satis_counter.agents --agent hermes=~/agent-counter --agent claude-code=~/cc-counter
        [--check-log claude-code=~/cc-check/checks.jsonl] [--lessons-file FILE]
        [--prices FILE] [--until 2026-12-14] [--days 7] [--json]

Each `--agent LABEL=FOLDER` is one agent's own counter folder (the nightly counter's `--dir`; the
label is the one that counter writes under, its `--agent`). The numbers of one agent are exactly
the weekly receipt's (`python3.12 -m satis_counter.receipt --dir FOLDER`), which stays the page with
the detail. This page reads the same files, calls no model, writes nothing, and holds counts,
dates and the labels you chose: no lesson text.

Two rules it keeps. A total adds only lines counted the same way: an agent whose numbers come from
its stored record is never added to one known only from your lesson file. And it prints no number
for a lesson learned on one agent and said again on another unless your lesson file notes it:
each counter reads one agent's record and knows only that agent's lessons.

`--check-log LABEL=FILE` is that agent's check log. When a file `starts.jsonl` lies beside it (the
log of session starts that `python3.12 -m satis_claude_code session-start --dir` writes; see
`claude-code.md`), the page says how often lessons were placed at a session's start.
"""

from __future__ import annotations

import sys

if __name__ == "__main__" and sys.version_info < (3, 12):
    sys.stderr.write(
        "satis_counter.agents: not run: Python %d.%d; this command needs 3.12 or later "  # noqa: UP031
        "(run it as `/full/path/to/pythonX.Y -m satis_counter.agents ...` with a newer Python)\n"
        % sys.version_info[:2]
    )
    sys.exit(2)

import argparse
import json
import re
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from . import receipt

LABEL = re.compile(r"[a-z0-9][a-z0-9._-]{0,31}\Z")
RECORD = "from the record"
REPORTED = "the agent's own report"
FILE_ONLY = "your lesson file only"
#: A check that did not see the end of the chat is not the check that was measured.
BLIND = "saw no history"


def _pairs(values: list[str] | None, what: str) -> dict[str, Path]:
    found: dict[str, Path] = {}
    for value in values or []:
        label, sep, path = value.partition("=")
        if not sep or not path or not LABEL.match(label):
            raise receipt.ReceiptError(f"{what} takes LABEL=PATH (a label like `hermes` or `claude-code`)")
        if label in found:
            raise receipt.ReceiptError(f"{what}: `{label}` is given twice")
        found[label] = Path(path).expanduser()
    return found


def _starts(check_log: Path | None, label: str, start: float, end: float) -> dict[str, int] | None:
    """What the session-start hook logged beside the check's log, or None when there is no such file."""
    path = check_log.parent / "starts.jsonl" if check_log is not None else None
    if path is None or not path.is_file():
        return None
    rows = [
        row
        for row in receipt._rows(path)
        if (t := receipt._number(row.get("t"))) is not None
        and start <= t < end
        and row.get("agent", label) == label
    ]
    placed = [row for row in rows if int(receipt._number(row.get("lessons")) or 0) > 0]
    return {
        "sessions": len(rows),
        "placed": len(placed),
        "with_other": sum(1 for row in placed if int(receipt._number(row.get("other")) or 0) > 0),
    }


def _blind(check_log: Path | None, start: float, end: float) -> int:
    if check_log is None:
        return 0
    return sum(
        1
        for row in receipt._rows(check_log)
        if row.get("history") is False
        and (t := receipt._number(row.get("t"))) is not None
        and start <= t < end
    )


def _lessons(path: Path | None, counted: list[str], days: tuple[str, str]) -> dict[str, Any] | None:
    """The lesson file read across agents: counts by label, never text."""
    if path is None:
        return None
    try:
        from satis_lessons import store
    except ImportError:
        return {"read": False, "why": "the `satis_lessons` folder is not beside `satis_counter`"}
    try:
        held = store.read(path)
    except store.LessonsError as error:
        return {"read": False, "why": " ".join(str(error).replace(str(Path.home()), "~").split())[:300]}
    kept = [row for row in held.lessons if store.kept(row)]
    labels = set(counted)
    for row in held.lessons:
        labels |= {row["from"]} if row.get("from") else set()
        scope = store.scope_of(row)
        labels |= set(scope) if isinstance(scope, list) else set()
        labels |= {entry["agent"] for entry in row.get("said_again", []) if entry.get("agent")}
    by_agent = {}
    for label in sorted(labels):
        given = store.select(held, agent=label)
        learned = [row for row in held.lessons if row.get("from") == label]
        by_agent[label] = {
            "given": len(given),
            "given_from_other": sum(1 for row in given if row.get("from") not in (None, label)),
            "learned": len(learned),
            "learned_kept": sum(1 for row in learned if store.kept(row)),
            "reported": sum(1 for row in learned if row.get("origin") == "reported"),
            # the file's own notes of a lesson said again on this agent in these days
            "noted": sum(
                entry.get("n", 1)
                for row in held.lessons
                for entry in row.get("said_again", [])
                if entry.get("agent", row.get("from")) == label and days[0] <= entry["on"] <= days[1]
            ),
            "noted_from_other": sum(
                entry.get("n", 1)
                for row in held.lessons
                for entry in row.get("said_again", [])
                if entry.get("agent") == label
                and row.get("from") not in (None, label)
                and days[0] <= entry["on"] <= days[1]
            ),
        }
    crossed = {"reply": 0, "step": 0}  # by the kind of the lesson that was said again elsewhere
    for row in held.lessons:
        for entry in row.get("said_again", []):
            if (
                entry.get("agent")
                and row.get("from") not in (None, entry["agent"])
                and days[0] <= entry["on"] <= days[1]
            ):
                crossed[store.kind_of(row)] += entry.get("n", 1)
    may_be, asks = None, 0
    try:
        from satis_lessons import crossing
    except ImportError:  # an older `satis_lessons` folder: the page stays as it was
        pass
    else:
        notes = crossing.read_notes(path)
        asks = sum(1 for note in notes if days[0] <= str(note.get("until", "")) <= days[1])
        may_be = sum(1 for pair in crossing.proposals(held, notes) if days[0] <= pair["on"] <= days[1])
    return {
        "read": True,
        "lessons": len(held.lessons),
        "kept": len(kept),
        "no_from": sum(1 for row in kept if not row.get("from")),
        "by_agent": by_agent,
        "crossed": crossed,
        "may_be_same": may_be,
        "crossing_asks": asks,
    }


def gather(
    agents: dict[str, Path],
    *,
    until: date,
    days: int = 7,
    check_logs: dict[str, Path] | None = None,
    prices: Path | None = None,
    lessons_file: Path | None = None,
) -> dict[str, Any]:
    if not agents:
        raise receipt.ReceiptError("name at least one agent: --agent LABEL=FOLDER")
    check_logs = check_logs or {}
    unknown = sorted(set(check_logs) - set(agents))
    if unknown:
        raise receipt.ReceiptError(f"--check-log names `{unknown[0]}`, which no --agent names")
    end = datetime.combine(until, datetime.min.time()).timestamp()
    start = datetime.combine(until - timedelta(days=days), datetime.min.time()).timestamp()
    counted = []
    for label, folder in agents.items():
        log = check_logs.get(label)
        try:
            found = receipt.gather(
                folder, until=until, days=days, check_log=log, prices=prices, lessons_file=None, agent=label
            )
        except receipt.ReceiptError as error:
            raise receipt.ReceiptError(f"{label}: {error}") from None
        counted.append(
            {
                "label": label,
                "grade": RECORD,
                "receipt": found,
                "check_blind": _blind(log, start, end),
                "starts": _starts(log, label, start, end),
            }
        )
    span = ((until - timedelta(days=days)).isoformat(), (until - timedelta(days=1)).isoformat())
    lessons = _lessons(lessons_file, list(agents), span)
    others = []
    if lessons and lessons["read"]:
        for label, row in lessons["by_agent"].items():
            if label not in agents:
                others.append({"label": label, "grade": REPORTED if row["reported"] else FILE_ONLY, **row})

    def total(key: str, period: str = "review") -> int:
        return sum(agent["receipt"][period][key] for agent in counted)

    costs = [agent["receipt"]["cost"] for agent in counted]
    cost_total = None
    if all(costs) and len(costs) > 1:
        priced = costs[0]["priced"]
        cost_total = {
            "priced": priced,
            **{
                period: {
                    "tokens": sum(c[period]["total"]["tokens"] for c in costs),
                    "nanousd": sum(c[period]["total"]["nanousd"] for c in costs),
                    "unpriced_runs": sum(c[period]["total"].get("unpriced_runs", 0) for c in costs),
                }
                for period in ("now", "before")
            },
        }
    return {
        "method": "agents-receipt-v1",
        "from": span[0],
        "to": span[1],
        "days": days,
        "agents": counted,
        "others": others,
        "total": {
            "grade": RECORD,
            "agents": len(counted),
            **{key: total(key) for key in ("stretches", "reviewed", "corrections", "again")},
            "before": {key: total(key, "review_before") for key in ("reviewed", "corrections", "again")},
        },
        "cost_total": cost_total,
        "lessons": lessons,
    }


def _table(rows: list[list[str]]) -> list[str]:
    widths = [max(len(row[i]) for row in rows) for i in range(len(rows[0]))]
    return [
        "  " + "   ".join(cell.ljust(width) for cell, width in zip(row, widths, strict=True)).rstrip()
        for row in rows
    ]


def _money(total: dict[str, Any], priced: bool) -> str:
    if not priced:
        return f"{total['tokens']:,} tokens"
    note = f" ({total['unpriced_runs']} runs have no price)" if total.get("unpriced_runs") else ""
    return f"${total['nanousd'] / 1e9:,.2f}{note}"


def _covered(cost: dict[str, Any], first: str) -> bool:
    """Whether the cost record reaches back before the period (so the earlier period is in it)."""
    return bool(cost["covers_from"]) and cost["covers_from"] < first


def _cost_notes(cost: dict[str, Any], found: dict[str, Any]) -> list[str]:
    """The weekly receipt's two caveats on a cost record that does not cover both periods."""
    notes = []
    first = date.fromisoformat(found["from"])
    before = (first - timedelta(days=found["days"])).isoformat()
    if _covered(cost, found["from"]) and cost["covers_from"] > before:
        held = (first - date.fromisoformat(cost["covers_from"])).days
        notes.append(
            f"    its cost record starts on {cost['covers_from']}: the bracket is {held} of the "
            f"{found['days']} days before, not a like-for-like period"
        )
    if cost["covers_from"] and cost["covers_from"] > found["from"]:
        notes.append(
            f"    its cost record starts on {cost['covers_from']}: earlier days are not in the number"
        )
    if cost.get("helper_files_not_read"):
        notes.append(
            f"    too low by its helper agents' calls: {cost['helper_files_not_read']:,} of their files "
            "were not read (`--helper-usage` on the cost command)"
        )
    if cost["covers_to"] and cost["covers_to"] < found["to"]:
        notes.append(
            f"    its cost record ends on {cost['covers_to']}: run {receipt.COST_CMD} again "
            "(your own folder if it differs)"
        )
    return notes


def describe(found: dict[str, Any]) -> str:
    days = found["days"]
    lines = [
        f"Your agents, {found['from']} to {found['to']} ({days} days); in brackets, the {days} days before",
        "Counts, dates and the labels you chose: no text from your chats.",
        "",
        "A correction: a place where the person told the agent it had done or said something wrong.",
        "Came back: a correction of a mistake a lesson kept from that same agent already covers",
        "(the weekly receipt's `came back`; `said_again` in your lesson file).",
        "Both are a model's reading of the chats, once a night; nobody checked them by hand.",
        f"How counted. `{RECORD}`: the nightly counter read that agent's own stored chats (you gave",
        "its counter folder with --agent).",
        f"`{REPORTED}`: no counter folder was given; your lesson file holds lessons the agent",
        "sent in itself (origin `reported`), so a low number can mean it stopped sending.",
        f"`{FILE_ONLY}`: no counter folder was given and nothing read that agent; its label",
        "only appears in your lesson file (a lesson's `from`, `scope` or `said_again`).",
        "",
        "Corrections",
    ]
    rows = [["agent", "stretches reviewed", "corrections", "came back", "how counted"]]
    for agent in found["agents"]:
        now, was = agent["receipt"]["review"], agent["receipt"]["review_before"]
        rows.append(
            [
                agent["label"],
                f"{now['reviewed']} of {now['stretches']} ({was['reviewed']} reviewed)",
                f"{now['corrections']} ({was['corrections']})",
                f"{now['again']} ({was['again']})",
                agent["grade"],
            ]
        )
    total = found["total"]
    if total["agents"] > 1:
        rows.append(
            [
                "total",
                f"{total['reviewed']} of {total['stretches']} ({total['before']['reviewed']} reviewed)",
                f"{total['corrections']} ({total['before']['corrections']})",
                f"{total['again']} ({total['before']['again']})",
                total["grade"],
            ]
        )
    for other in found["others"]:
        rows.append(
            [
                other["label"],
                "not read",
                "not counted",
                f"{other['noted']} noted in your file",
                other["grade"],
            ]
        )
    lines += _table(rows)
    if found["others"]:
        names = ", ".join(f"`{other['label']}`" for other in found["others"])
        lines.append(f"  Not in the total: {names} (not counted from a record).")
    if total["agents"] > 1:
        lines.append(
            "  The total is a sum of separate counts: each agent has its own lessons and its own review."
        )
    stopped = [agent["label"] for agent in found["agents"] if agent["receipt"]["stopped"]]
    if stopped:
        lines.append("  The counter is STOPPED for: " + ", ".join(stopped) + " (see STOPPED in its folder).")

    lines += ["", "What each agent cost (its own model calls; the detail by class is on its weekly receipt)"]
    for agent in found["agents"]:
        cost = agent["receipt"]["cost"]
        if cost is None:
            lines.append(f"  {agent['label']}: not measured (no cost file in its counter folder)")
        else:
            earlier = (
                _money(cost["before"]["total"], cost["priced"])
                if _covered(cost, found["from"])
                else "not in the cost record"
            )
            lines.append(
                f"  {agent['label']}: {_money(cost['now']['total'], cost['priced'])} ({earlier})   {RECORD}"
            )
            lines += _cost_notes(cost, found)
    whole = found["cost_total"]
    if whole:
        earlier = (
            _money(whole["before"], whole["priced"])
            if all(_covered(agent["receipt"]["cost"], found["from"]) for agent in found["agents"])
            else "not in every agent's cost record"
        )
        lines.append(f"  total: {_money(whole['now'], whole['priced'])} ({earlier})")
    elif total["agents"] > 1:
        lines.append("  No total: it would leave out an agent whose cost is not measured.")

    lines += ["", "The check before a tool call"]
    for agent in found["agents"]:
        check = agent["receipt"]["check"]
        if check is None:
            lines.append(
                f"  {agent['label']}: not switched on, or its log was not given (--check-log LABEL=FILE)"
            )
        elif not check["seen"]:
            lines.append(f"  {agent['label']}: nothing in its log for these days")
        else:
            blind = agent["check_blind"]
            sight = (
                "it saw the end of the chat"
                if not blind
                else f"it {BLIND}: not the check that was measured"
                if blind == check["seen"]
                else f"on {blind:,} of them it {BLIND}"
            )
            lines += [
                f"  {agent['label']}: {check['seen']:,} tool calls seen, a model asked on "
                f"{check['asked']:,}, flagged {check['flagged']:,}, stopped {check['stopped']:,}, "
                f"failed {check['failed']:,}",
                f"    ({sight})",
            ]
    if total["agents"] > 1:
        lines.append("  No total: the agents' checks do not see the same things.")

    lessons = found["lessons"]
    lines += ["", "Lessons across your agents"]
    if lessons is None:
        lines.append("  Your lesson file was not given (--lessons-file FILE).")
    elif not lessons["read"]:
        lines.append(f"  Your lesson file could not be read: {lessons['why']}")
    else:
        lines.append(f"  Your lesson file holds {lessons['lessons']} lessons; you keep {lessons['kept']}.")
        rows = [["agent", "learned on it (kept)", "it is given", "of those, learned on another agent"]]
        for label, row in lessons["by_agent"].items():
            rows.append(
                [
                    label,
                    f"{row['learned']} ({row['learned_kept']})",
                    str(row["given"]),
                    str(row["given_from_other"]),
                ]
            )
        lines += _table(rows)
        if lessons["no_from"]:
            lines.append(
                f"  {lessons['no_from']} kept lessons name no agent they were learned on (typed by hand)."
            )
        lines.append(
            "  `It is given` is what the file's scope says today, not proof the agent read or followed it."
        )
        for agent in found["agents"]:
            starts = agent["starts"]
            if starts:
                lines += [
                    f"  {agent['label']}: {starts['sessions']:,} sessions started in these days; lessons "
                    f"were placed in {starts['placed']:,},",
                    f"    in {starts['with_other']:,} of them with a lesson learned on another agent.",
                ]
        crossed = sum(row["noted_from_other"] for row in lessons["by_agent"].values())
        if crossed:
            kinds = lessons["crossed"]
            lines.append(
                f"  Your file notes {crossed} time{'' if crossed == 1 else 's'} in these days that a lesson "
                "was said again on an agent other than the one it was learned on"
            )
            lines.append(
                f"    ({kinds['reply']} about a reply, {kinds['step']} about a tool step). Each is your own "
                "note or your yes to a pair."
            )
        if lessons["may_be_same"]:
            n = lessons["may_be_same"]
            lines += [
                f"  {n} pair{'' if n == 1 else 's'} of lessons from different agents may say the same thing "
                "(a model's reading, not a count):",
                "    `python3.12 -m satis_lessons crossing FILE` lists them;",
                "    `python3.12 -m satis_lessons same FILE LATER EARLIER` is your yes to one.",
            ]
        if lessons["crossing_asks"]:
            lines += [
                "  A lesson learned on one agent and said again on another is counted here only after",
                "  your yes: each counter knows only its own agent's lessons and writes such a repeat",
                "  down as a new lesson.",
            ]
        else:
            lines += [
                "  Not counted: a lesson learned on one agent and said again on another. Each counter reads",
                "  one agent and knows only that agent's lessons, so (when your counters keep one lesson",
                "  file) such a repeat is written down as a new lesson. To look for such pairs:",
                "  `python3.12 -m satis_lessons crossing FILE --ask-command ...`; your yes to one: `same`.",
            ]
    lines += [
        "",
        "Not on this page: whether a lesson changed what any agent did, whether the work stayed as",
        "good, and anything about an agent no counter reads.",
    ]
    return "\n".join(lines)


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="satis_counter.agents", description=(__doc__ or "").split("\n\n")[0])
    p.add_argument("--agent", action="append", metavar="LABEL=FOLDER", help="an agent's counter folder")
    p.add_argument("--check-log", action="append", metavar="LABEL=FILE", help="that agent's check log")
    p.add_argument("--lessons-file", help="the lesson file you own")
    p.add_argument("--prices", help="a price file, for money (else tokens)")
    p.add_argument("--until", help="the day after the last day counted, YYYY-MM-DD (default: today)")
    p.add_argument("--days", type=int, default=7, help="days in the period (default 7)")
    p.add_argument("--json", action="store_true", help="the numbers as JSON (never lesson text)")
    return p


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        until = date.fromisoformat(args.until) if args.until else date.fromtimestamp(time.time())
        found = gather(
            _pairs(args.agent, "--agent"),
            until=until,
            days=args.days,
            check_logs=_pairs(args.check_log, "--check-log"),
            prices=Path(args.prices) if args.prices else None,
            lessons_file=Path(args.lessons_file).expanduser() if args.lessons_file else None,
        )
    except (receipt.ReceiptError, ValueError) as error:
        print(f"satis_counter.agents: {error}", file=sys.stderr)
        return 2
    if args.json:
        for agent in found["agents"]:
            page = agent["receipt"]
            for period in ("review", "review_before"):
                page[period] = {key: value for key, value in page[period].items() if key != "texts"}
            for period in ("now", "before"):
                if page["cost"]:
                    del page["cost"][period]["jobs"]
                    del page["cost"][period]["main_models"]
        print(json.dumps(found, indent=1, sort_keys=True))
    else:
        print(describe(found))
    return 0


if __name__ == "__main__":
    sys.exit(main())
