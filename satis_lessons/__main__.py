"""The lesson file from the command line.

    python -m satis_lessons check FILE
    python -m satis_lessons from-counter --dir COUNTER_FOLDER --agent hermes --out FILE [--group agent]
    python -m satis_lessons review FILE [--dir COUNTER_FOLDER] [--list | --keep ID ... --drop ID ...]
    python -m satis_lessons review FILE [--dir COUNTER_FOLDER] --sheet | --undo
    python -m satis_lessons block FILE [--agent LABEL] [--max-chars N] [--limit N] [--out LESSONS.md]
    python -m satis_lessons crossing FILE [--ask-command "CMD ..."] [--days 7] [--until YYYY-MM-DD]
    python -m satis_lessons same FILE LATER_ID EARLIER_ID
    python -m satis_lessons export --lessons-file FILE [--about-file A] [--for LABEL] [--format markdown|text]
    python -m satis_lessons import-text --lessons-file FILE --from LABEL [--source FILE|-]

`check` prints every problem by line (never the lesson's text) and exits 1 when the file is not
valid. `from-counter` brings a nightly counter's lessons and repeats into FILE (made when it is
not there; never written over when it cannot be read) and prints counts; a lesson it adds is
`proposed`, and no agent is given it until you keep it. `review` is where you do that: it shows
each proposed lesson and asks keep or drop (`--list` only shows them; `--keep` and `--drop` take
numbers and ask nothing). With six or more waiting it shows them in piles sorted by rule (said
more than once; said once; said once long ago) and takes one answer for a pile; a lesson that
holds a command, an address or a path is always asked about by itself (`--one-by-one`: no piles).
`--sheet` prints the waiting lessons, marked by rule, for the person's own agent to ask the person
once (it writes nothing); `--via sheet` goes on the `--keep`/`--drop` line that sheet prints;
`--undo` takes back the latest batch of keeps and drops.
`block` prints the kept
lessons as one plain block to paste into an agent's instructions. `crossing` asks once, through
your own command, which of the lessons learned lately on one agent say what an earlier lesson of
another agent says, and notes the pairs by number (without `--ask-command` it only counts what it
would ask). `same` is your yes to a pair: the later lesson is replaced by the earlier one, which
notes that it was said again on the other agent.
`export` prints the kept lessons (and, with `--about-file`, the kept about entries) as one plain
page to paste where the person chooses; it writes nothing. `import-text` reads plain text, one
candidate lesson a line, and adds each new one as `proposed`: `review` keeps or drops them.
"""

from __future__ import annotations

import argparse
import shlex
import sys
from datetime import date
from pathlib import Path

from . import about as ab
from . import bridge as b
from . import crossing as x
from . import review as r
from . import store as s


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="satis_lessons", description="The lesson file (satis-lessons/1).")
    commands = parser.add_subparsers(dest="command", required=True)
    check = commands.add_parser("check")
    check.add_argument("file")
    bring = commands.add_parser("from-counter")
    bring.add_argument("--dir", required=True)
    bring.add_argument("--group", default="agent")  # the counter's own default
    bring.add_argument("--agent", required=True)
    bring.add_argument("--out", required=True)
    review = commands.add_parser("review")
    review.add_argument("file")
    review.add_argument("--dir")
    review.add_argument("--group", default="agent")
    review.add_argument("--list", action="store_true")
    review.add_argument("--one-by-one", action="store_true")
    review.add_argument("--keep", type=int, nargs="*", default=[])
    review.add_argument("--drop", type=int, nargs="*", default=[])
    review.add_argument("--sheet", action="store_true")
    review.add_argument("--undo", action="store_true")
    review.add_argument("--via", choices=["sheet"])
    block = commands.add_parser("block")
    block.add_argument("file")
    block.add_argument("--agent")
    block.add_argument("--max-chars", type=int)
    block.add_argument("--limit", type=int)
    block.add_argument("--out")
    cross = commands.add_parser("crossing")
    cross.add_argument("file")
    cross.add_argument("--ask-command")
    cross.add_argument("--days", type=int, default=7)
    cross.add_argument("--until")
    cross.add_argument("--timeout", type=float, default=x.TIMEOUT)
    yes = commands.add_parser("same")
    yes.add_argument("file")
    yes.add_argument("later", type=int)
    yes.add_argument("earlier", type=int)
    export_p = commands.add_parser("export")
    export_p.add_argument("--lessons-file", required=True)
    export_p.add_argument("--about-file")
    export_p.add_argument("--for", dest="label")
    export_p.add_argument("--format", choices=b.FORMATS, default="markdown")
    take = commands.add_parser("import-text")
    take.add_argument("--lessons-file", required=True)
    take.add_argument("--from", dest="label", required=True)
    take.add_argument("--source", default="-")
    args = parser.parse_args(argv)
    try:
        if args.command == "check":
            try:
                content = Path(args.file).expanduser().read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError) as exc:
                raise s.LessonsError(f"cannot be read ({type(exc).__name__})") from None
            store, problems = s.check_text(content)
            for problem in problems:
                print(problem)
            if store is None:
                print("not valid")
                return 1
            c = s.counts(store)
            print(
                f"valid {s.FORMAT}: {c['lessons']} lessons ({c['kept']} kept; {c['reply']} reply, "
                f"{c['step']} step), said again {c['said_again']} time{'' if c['said_again'] == 1 else 's'}, "
                f"learned on {c['agents']} agent{'' if c['agents'] == 1 else 's'}"
            )
            return 0
        if args.command == "from-counter":
            changed = s.bring(args.dir, args.group, args.agent, args.out)
            print(
                f"{changed['added']} lessons added, {changed['said_again']} repeats added, "
                f"{changed['skipped']} left out (no text, no place in the record, or over "
                f"{s.TEXT_MAX} characters); "
                f"the file holds {changed['lessons']} ({changed['kept']} kept, "
                f"{changed['proposed']} proposed)"
            )
            if changed.get("set_back"):
                print(
                    f"{changed['set_back']} lessons an earlier version had kept without asking you "
                    "were set back to proposed"
                )
            if changed["proposed"]:
                print(
                    "no agent is given a proposed lesson; keep or drop each with "
                    f"{r.command()} review {shlex.quote(str(args.out))}"
                )
            if changed["filled"]:
                print(
                    f"{changed['filled']} of the counter's lessons carry no tool (an older counter); "
                    "it was read from the step each corrected, in the counter's `import/`"
                )
            if n := changed["warnings"]:
                print(f"{n} warning{'' if n == 1 else 's'}: `check` says which lines")
            return 0
        if args.command == "review":
            deciding = bool(args.keep or args.drop)
            if sum((args.list, args.sheet, args.undo, deciding)) > 1:
                raise s.LessonsError("give one of --list, --sheet, --undo, or --keep/--drop")
            if args.via and not deciding:
                raise s.LessonsError("--via goes with --keep or --drop")
            if args.sheet:
                print("\n".join(r.sheet(args.file, args.dir, args.group)))
                return 0
            if args.undo:
                back = r.undo(args.file)
                if back is None:
                    print("nothing to undo: no batch of keeps and drops is recorded in this file")
                    return 0
                print(
                    f"taken back: {back['back']} lesson{'' if back['back'] == 1 else 's'} waiting again"
                    + (f"; {back['left']} changed since by hand, left as they are" if back["left"] else "")
                    + f"; {back['waiting']} waiting in all"
                )
                return 0
            if args.list:
                store = s.read(Path(args.file).expanduser())
                s.set_back(store)
                rows = r.waiting(store)
                words = r.said_words(args.dir, args.group, rows)
                if len(rows) < r.PILES_FROM:
                    for lesson in rows:
                        print("\n".join(r.shown(lesson, words.get(lesson["id"]))))
                else:
                    sorted_ = r.piles(rows)
                    for name, title in r.PILES:
                        if sorted_[name]:
                            numbers = " ".join(str(lesson["id"]) for lesson in sorted_[name])
                            print(f"== {len(sorted_[name])}: {title} (numbers: {numbers}) ==")
                        for lesson in sorted_[name]:
                            print("\n".join(r.shown(lesson, words.get(lesson["id"]))))
                print(f"{len(rows)} waiting for your decision")
                return 0
            if deciding:
                print(r.summary(r.decide(args.file, args.keep, args.drop, args.via or "by hand")))
                return 0
            if not (r.terminal() and r.terminal(sys.stdout)):
                print(
                    "satis_lessons review: not on a terminal, so nothing was asked. "
                    "Use --list, or --keep and --drop with numbers.",
                    file=sys.stderr,
                )
                return 2
            print(r.summary(r.run(args.file, args.dir, args.group, one_by_one=args.one_by_one)))
            return 0
        if args.command == "crossing":
            try:
                until = date.fromisoformat(args.until) if args.until else None
            except ValueError:
                raise s.LessonsError("--until is a date, YYYY-MM-DD") from None
            got = x.ask(args.file, args.ask_command, args.days, until, args.timeout)
            if not got["new"]:
                print("nothing to ask: no lesson of these days has an earlier lesson of another agent")
                return 0
            what = (
                f"{got['new']} lesson{'' if got['new'] == 1 else 's'} learned in these days, held against "
                f"{got['against']} earlier one{'' if got['against'] == 1 else 's'} of other agents "
                f"({got['chars']:,} characters)"
            )
            if got["left_out"]:
                what += f"; {got['left_out']} earlier ones had no room"
            if got["waiting"]:
                what += f"; {got['waiting']} more wait for the next ask"
            if not got["called"]:
                print(f"would ask: {what}. No call without --ask-command.")
                return 0
            print(f"asked once: {what}.")
            print(
                f"{got['pairs']} pair{'' if got['pairs'] == 1 else 's'} may be the same lesson"
                + (f"; {got['refused']} named pairs could not be one (left out)" if got["refused"] else "")
                + ". Nothing in the lesson file changed; a pair counts only after `same FILE LATER EARLIER`."
            )
            held = s.read(Path(args.file).expanduser())
            for pair in x.proposals(held, x.read_notes(args.file)):
                print(
                    f"  lesson {pair['new']} ({pair['said_on']}, {pair['on']}) may be lesson "
                    f"{pair['old']} ({pair['learned_on']}) said again"
                )
            return 0
        if args.command == "export":
            return export(args)
        if args.command == "import-text":
            return import_text(args)
        if args.command == "same":
            done = x.same(args.file, args.later, args.earlier)
            print(
                f"lesson {args.later} is now replaced by lesson {args.earlier}, which notes it was said "
                f"again on {done['day']}" + (f" on {done['said_on']}" if done["said_on"] else "")
            )
            if not done["reaches"]:
                print(
                    f"lesson {args.earlier} is not given to {done['said_on']} (its scope); add that "
                    "label to its `scope` if it should hold there"
                )
            return 0
        text = s.block(s.read(Path(args.file).expanduser()), args.agent, args.max_chars, args.limit)
        if args.out:
            out = Path(args.out).expanduser().resolve()
            if s._repository_above(out.parent) is not None:
                raise s.LessonsError(
                    "the block holds the person's words: choose a folder outside any repository"
                )
            out.write_text(text, encoding="utf-8")
            out.chmod(0o600)
        else:
            sys.stdout.write(text)
        return 0
    except s.LessonsError as exc:
        print(f"satis_lessons: {exc}", file=sys.stderr)
        return 2


def export(args: argparse.Namespace) -> int:
    """The page on stdout; a file the checker refuses: one line on stderr, exit 2 (no path, no text)."""
    if args.label is not None and not s._is_label(args.label):
        raise s.LessonsError("--for is a label: lower-case letters, digits, `.`, `_`, `-`; at most 32")
    try:
        store = s.read(Path(args.lessons_file).expanduser())
    except s.LessonsError:
        print(
            "satis_lessons: the lesson file cannot be read or is not valid; `check` says which lines",
            file=sys.stderr,
        )
        return 2
    s.set_back(store)  # in memory only: a counted lesson nobody kept is not printed
    entries = None
    if args.about_file:
        try:
            entries = ab.read(args.about_file).entries
        except s.LessonsError:
            print(
                "satis_lessons: the about file cannot be read or is not valid; "
                "`about check` says which lines",
                file=sys.stderr,
            )
            return 2
    sys.stdout.write(b.export_page(store.lessons, entries, args.label, args.format))
    return 0


def import_text(args: argparse.Namespace) -> int:
    """One line of counts, then the reminder that nothing was kept. Never a lesson's text."""
    try:
        if args.source == "-":
            text = sys.stdin.read()
        else:
            text = Path(args.source).expanduser().read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise s.LessonsError(f"the text to import cannot be read ({type(exc).__name__})") from None
    found, too_long = b.read_candidates(text)
    got = b.import_candidates(args.lessons_file, args.label, found, too_long=too_long)
    line = (
        f"{got['read']} line{'' if got['read'] == 1 else 's'} read: {got['added']} added as proposed, "
        f"{got['already']} already in the file, {got['too_long']} over {s.TEXT_MAX} characters"
    )
    if got["skipped"]:
        line += f", {got['skipped']} left out (at most {b.ADD_MAX} are added in one run; run it again)"
    print(line)
    print("Proposed, not kept: run review to keep or drop them.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
