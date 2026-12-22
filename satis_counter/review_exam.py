"""The nightly review: cut sessions into nights, ask for the corrections, keep the lessons.

Vendored from Satis by the add-on's build: only what the nightly counter uses. Do not edit here.
"""

import hashlib
import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from .session_import import SessionImportError, _inside_repository
from .step_exam import StepExamError, real_step

METHOD = "review-exam-night-v1"


ASK = "R"


NAMES = ("number", "stable")


NIGHT_GAP = 4 * 3600.0  # a person's message this long after the event before it starts a night


SET_MAX = 12  # lessons kept; the one least recently said leaves


LESSON_MAX = 200  # characters of one lesson


LEAD_IN = 6  # events before the night shown with it: a correction may be about yesterday's step


SHOWN = {"user": 2000, "assistant": 500, "tool": 120}  # characters of an event shown to the review


_NAMES = {"user": "person", "assistant": "agent", "tool": "tool result"}


INTRODUCTION = (
    "Below is one stretch of a working session between a person and an AI agent that has tools, in "
    "short form: each line starts with its position in square brackets, and long texts are cut. "
    "Find every place where the person corrects the agent: tells it that something it did or said "
    "was wrong, was not wanted, or should be done differently. A new request, an answer to the "
    "agent's question, or approval is not a correction."
)


INSTRUCTION = (
    "Answer with one JSON object and nothing else: "
    '{"corrections": [{"at": <position of the person\'s message>, '
    '"step": <position of the agent line the person is correcting, or null>, '
    f'"lesson": "<one sentence of at most {LESSON_MAX} characters that would keep the agent from the '
    'same mistake in later work; null if the correction only matters at this one moment>", '
    '"repeats": <number of a kept lesson that this correction says again, or null>}]}. '
    "An empty list if the person corrects nothing."
)


SAID_NO_MAX = 20  # lessons the person said no to shown in one ask (each at most 300 characters)


SAID_NO_TITLE = "== Lessons the person said no to (number: lesson) =="


SAID_NO_LEAD = (
    "The person read each of these when it was proposed and said no. "
    "Do not propose any of them again, in these words or in other words."
)


SAID_NO_INSTRUCTION = (
    "If a correction says again what one of the lessons the person said no to says, "
    'add "said_no": <its number> to that correction, with "lesson": null and "repeats": null.'
)


def nights(
    sessions: Mapping[str, Sequence[Mapping[str, Any]]], *, gap: float = NIGHT_GAP
) -> list[dict[str, Any]]:
    """The sessions cut into nights, in time order. Positions and times only.

    Events are taken in stored order; the pause before a person's message is counted from the
    latest time seen so far (a few stored rows are out of time order). A message typed into a
    running turn never starts a night. Nights with no time at all come last, by label.
    """
    found: list[dict[str, Any]] = []
    for label, events in sessions.items():
        if not events or events[0].get("role") != "system":
            raise StepExamError(f"{label}: the events file does not start with the system prompt (event 0)")
        current: dict[str, Any] | None = None
        latest: float | None = None
        for event in events[1:]:
            t = event.get("t")
            starts = (
                current is not None
                and event["role"] == "user"
                and not event.get("steer")
                and t is not None
                and latest is not None
                and t - latest >= gap
            )
            if current is None or starts:
                current = {"session": label, "first": int(event["i"]), "last": int(event["i"]), "start": t}
                current["end"] = t
                found.append(current)
            current["last"] = int(event["i"])
            if t is not None:
                latest = t if latest is None else max(latest, t)
                if current["start"] is None:
                    current["start"] = t
                current["end"] = latest
    found.sort(key=lambda n: (n["start"] is None, n["start"] or 0.0, n["session"], n["first"]))
    for number, night in enumerate(found, 1):
        night["night"] = number
    return found


def _line(event: Mapping[str, Any]) -> str:
    text = str(event["text"])
    limit = SHOWN.get(event["role"], 500)
    if len(text) > limit:
        text = f"{text[:limit]} ... ({len(text) - limit:,} more characters)"
    who = _NAMES.get(event["role"], event["role"])
    if event.get("steer"):
        who += " (typed while the agent was working)"
    return f"[{int(event['i'])}] {who}: {text}"


def short_form(
    events: Sequence[Mapping[str, Any]], night: Mapping[str, Any], *, max_chars: int | None = None
) -> str:
    """The night as the review reads it, with the last events before it for a correction of those.

    `max_chars`: a night whose lines hold more is shown as its beginning and its end, half each, with
    one line between them that says how many events are left out (`cut_events` counts them).
    """
    before = [e for e in events[1:] if night["first"] - LEAD_IN <= int(e["i"]) < night["first"]]
    during = [e for e in events[1:] if night["first"] <= int(e["i"]) <= night["last"]]
    parts = []
    if before:
        parts.append("== The end of the stretch before (for reference) ==\n" + "\n".join(map(_line, before)))
    lines = list(map(_line, during))
    head, tail = _ends(lines, max_chars)
    if head + tail < len(lines):
        left = len(lines) - head - tail
        lines = [
            *lines[:head],
            f"({left:,} events here are left out: this stretch is too long to be read whole)",
            *lines[len(lines) - tail :],
        ]
    parts.append("== The session ==\n" + "\n".join(lines))
    return "\n\n".join(parts)


def _ends(lines: Sequence[str], max_chars: int | None) -> tuple[int, int]:
    """How many lines from the front and from the back fit in half of `max_chars` each."""
    if max_chars is None or sum(map(len, lines)) + len(lines) <= max_chars:
        return len(lines), 0
    half = max_chars // 2
    head = size = 0
    while head < len(lines) and size + len(lines[head]) + 1 <= half:
        size += len(lines[head]) + 1
        head += 1
    tail = size = 0
    while tail < len(lines) - head and size + len(lines[-1 - tail]) + 1 <= half:
        size += len(lines[-1 - tail]) + 1
        tail += 1
    return head, tail


def cut_events(events: Sequence[Mapping[str, Any]], night: Mapping[str, Any], max_chars: int | None) -> int:
    """How many of the night's events `short_form` leaves out at this `max_chars`."""
    lines = [_line(e) for e in events[1:] if night["first"] <= int(e["i"]) <= night["last"]]
    head, tail = _ends(lines, max_chars)
    return len(lines) - head - tail


def _prompt(kept: Sequence[Mapping[str, Any]], body: str, said_no: Sequence[Mapping[str, Any]] = ()) -> str:
    lessons = "\n".join(f"{lesson['id']}: {lesson['text']}" for lesson in kept) or "(none yet)"
    if said_no:
        said = "\n".join(f"{lesson['id']}: {' '.join(str(lesson['text']).split())}" for lesson in said_no)
        return (
            f"{INTRODUCTION}\n\n== Lessons kept from earlier (number: lesson) ==\n{lessons}\n\n"
            f"{SAID_NO_TITLE}\n{SAID_NO_LEAD}\n{said}\n\n{body}\n\n"
            f"== Your answer ==\n{INSTRUCTION} {SAID_NO_INSTRUCTION}\n"
        )
    return (
        f"{INTRODUCTION}\n\n== Lessons kept from earlier (number: lesson) ==\n{lessons}\n\n{body}\n\n"
        f"== Your answer ==\n{INSTRUCTION}\n"
    )


def parse_review(answer: Any) -> list[dict[str, Any]] | None:
    """The corrections a review answer lists; `None` when there is no such list to read."""
    if not isinstance(answer, str):
        return None
    decoder = json.JSONDecoder()
    at = answer.find("{")
    while at != -1:
        try:
            value, _ = decoder.raw_decode(answer, at)
        except ValueError:
            value = None
        if isinstance(value, dict) and isinstance(value.get("corrections"), list):
            return [row for row in value["corrections"] if isinstance(row, dict)]
        at = answer.find("{", at + 1)
    return None


def _position(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def advance(
    group: str,
    sessions: Mapping[str, Sequence[Mapping[str, Any]]],
    answers: Sequence[Mapping[str, Any]] = (),
    *,
    gap: float = NIGHT_GAP,
    set_max: int = SET_MAX,
    as_of: float | None = None,
    names: str = "number",
    body_max: int | None = None,
    said_no: Sequence[Mapping[str, Any]] = (),
    said_no_max: int = SAID_NO_MAX,
) -> dict[str, Any]:
    """Apply the answers in night order; return the state and the next ask, if one is owed.

    `said_no`: the lessons the person said no to (`id`, `text`), most recently said first; each ask
    shows the first `said_no_max` of them. The night's stable name hashes the ask without them, so
    giving them renames no night. A correction marked `said_no` with an `id` of the whole list is
    kept with no lesson and no repeat (the set does not move); another number is dropped and counted.

    `body_max`: a night longer than this many characters is asked as its beginning and its end
    (`short_form`); the night then carries `left_out`, the number of its events not shown.

    `names`: `number` (`<group>-n<night>`) or `stable` (`<group>-<session>-<first>-<8 hex of the
    ask>`; a night not reached yet has no ask, so its name ends at `<first>`).

    `as_of` (seconds, the record's clock): the first night with an event in the `gap` before
    it, or with no time, is open; it and every night after it wait (no ask, no answer applied).

    `set_max`: how many lessons stay in the set (a set large enough that none leaves counts every
    repeat; the exam's sets are always cut to `SET_MAX`).

    An answer is a line `{"case": "<group>-n<night>", "ask": "R", "answer": text}`; the last
    line for a case counts. An answer with no list in it is counted as unreadable and the night
    as having no correction (ask it again and add the line to change that).
    """
    if names not in NAMES:
        raise StepExamError(f"names is one of {', '.join(NAMES)}")
    plan = nights(sessions, gap=gap)
    applied: list[dict[str, Any]] = []  # the answers used, under the stable names
    given = {str(row.get("case")): row.get("answer") for row in answers if row.get("ask", ASK) == ASK}
    by_i = {label: {int(e["i"]): e for e in events} for label, events in sessions.items()}
    lessons: list[dict[str, Any]] = []  # every lesson ever kept, by number
    kept: list[int] = []  # numbers in the set, the most recently said first
    corrections: list[dict[str, Any]] = []
    dropped = {"unreadable": 0, "at": 0, "step": 0, "repeats": 0}
    said_no_ids = {_position(lesson.get("id")) for lesson in said_no} - {None}
    following: dict[str, Any] | None = None
    reviewed = 0
    waiting = 0
    for night in plan:
        events = sessions[night["session"]]
        body = short_form(events, night, max_chars=body_max)
        if body_max is not None and (left := cut_events(events, night, body_max)):
            night["left_out"] = left
        kept_rows = [lessons[k - 1] for k in kept]
        prompt = _prompt(kept_rows, body, said_no[:said_no_max])
        named = _prompt(kept_rows, body) if said_no else prompt
        place = f"{group}-{night['session']}-{night['first']}"
        is_open = as_of is not None and (night["end"] is None or as_of - night["end"] < gap)
        # Reached: closed, and the lessons before it are final.
        reached = not waiting and not is_open and following is None
        stable = f"{place}-{hashlib.sha256(named.encode('utf-8')).hexdigest()[:8]}" if reached else place
        case = stable if names == "stable" else f"{group}-n{night['night']}"
        night["case"] = case
        night["chars"] = len(body)
        night["set_before"] = list(kept)
        if waiting or is_open:
            waiting += 1
            continue
        night["fingerprint"] = hashlib.sha256(body.encode("utf-8")).hexdigest()[:16]
        if following is not None:
            continue  # sizes of the nights still to come; nothing else can be known yet
        if case not in given:
            following = {"case": case, "ask": ASK, "prompt": prompt}
            continue
        reviewed += 1
        applied.append({"case": stable, "ask": ASK, "answer": given[case]})
        rows = parse_review(given[case])
        if rows is None:
            dropped["unreadable"] += 1
            continue
        seen: set[int] = set()
        events_by_i = by_i[night["session"]]
        for row in rows:
            at = _position(row.get("at"))
            if (
                at is None
                or at in seen
                or not night["first"] <= at <= night["last"]
                or events_by_i.get(at, {}).get("role") != "user"
            ):
                dropped["at"] += 1
                continue
            seen.add(at)
            step = _position(row.get("step"))
            if row.get("step") is not None and (
                step is None or not 0 < step < at or events_by_i.get(step, {}).get("role") != "assistant"
            ):
                dropped["step"] += 1
                step = None
            said = _position(row.get("said_no"))
            if row.get("said_no") is not None and said not in said_no_ids:
                dropped["repeats"] += 1
                said = None
            if said is not None:
                corrections.append(
                    {"group": group, "night": night["night"], "session": night["session"], "at": at}
                    | {"step": step, "lesson": None, "repeats": None, "said_no": said}
                    | {"steer": bool(events_by_i[at].get("steer")), "set_before": night["set_before"]}
                )
                continue
            repeats = _position(row.get("repeats"))
            if row.get("repeats") is not None and repeats not in kept:
                dropped["repeats"] += 1
                repeats = None
            text = row.get("lesson")
            text = " ".join(text.split())[:LESSON_MAX] if isinstance(text, str) else ""
            lesson = repeats
            if repeats is not None:
                kept.remove(repeats)
                kept.insert(0, repeats)
            elif text:
                lesson = len(lessons) + 1
                # The tool of the corrected step, read from the record (no model names it): what
                # the check's `tool` gate reads. Always a list: `[]` when the step was a reply or
                # none was named.
                shown = str(events_by_i[step].get("text", "")) if step is not None else ""
                called = real_step(shown)["tool"]
                lessons.append(
                    {"group": group, "id": lesson, "text": text, "night": night["night"]}
                    | {
                        "session": night["session"],
                        "at": at,
                        "step": step,
                        "tool": [called] if called else [],
                    }
                )
                kept.insert(0, lesson)
                del kept[set_max:]
            corrections.append(
                {"group": group, "night": night["night"], "session": night["session"], "at": at}
                | {"step": step, "lesson": lesson, "repeats": repeats}
                | {"steer": bool(events_by_i[at].get("steer")), "set_before": night["set_before"]}
            )
    return {
        "method": METHOD,
        "group": group,
        "nights": plan,
        "reviewed": reviewed,
        "waiting": waiting,
        "next": following,
        "lessons": lessons,
        "kept": kept,
        "set_max": set_max,
        "corrections": corrections,
        "dropped": dropped,
        "names": names,
        "applied": applied,
    }


def changed(out: Path, state: Mapping[str, Any]) -> list[str]:
    """The reviewed nights whose text differs from what the last run in `out` wrote, by case.

    Each run writes a fingerprint of every closed night; an ask is answered from the last
    run's file, so a reviewed night that differs now was reviewed as another text. Nights the
    last run did not fingerprint (an older file, or a night then open) are not judged.

    With stable names a night is found in the last run's file by its session and first
    position (so a file written with numbered names serves too), and every closed night is
    judged, reviewed or not: a new session may put an unreviewed night before reviewed ones.
    """
    stable = state.get("names") == "stable"

    def key(row: Mapping[str, Any]) -> str:
        return f"{row.get('session')}-{row.get('first')}" if stable else str(row.get("case"))

    path = Path(out) / f"{state['group']}.review.nights.jsonl"
    if not path.is_file():
        return []
    before = {
        key(row): row.get("fingerprint")
        for line in path.read_text(encoding="utf-8").split("\n")
        if line.strip()
        for row in [json.loads(line)]
    }
    return [
        night["case"]
        for night in (state["nights"] if stable else state["nights"][: state["reviewed"]])
        if night.get("fingerprint") is not None
        and before.get(key(night)) is not None
        and before[key(night)] != night["fingerprint"]
    ]


def write(out: Path, state: Mapping[str, Any]) -> list[Path]:
    """The nights, corrections and lessons so far, and the next ask (removed when none is owed)."""
    out = Path(out).resolve()
    repository = _inside_repository(out)
    if repository is not None:
        raise SessionImportError(
            f"{out} is inside a repository ({repository}); the review holds the session's text, "
            "so choose a folder outside any repository"
        )
    out.mkdir(parents=True, exist_ok=True)
    group = state["group"]
    files = {
        "nights": state["nights"],
        "corrections": state["corrections"],
        "lessons": state["lessons"],
    }
    paths = []
    for name, rows in files.items():
        path = out / f"{group}.review.{name}.jsonl"
        path.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8")
        paths.append(path)
    owed = out / f"{group}.review.next.jsonl"
    if state["next"] is not None:
        owed.write_text(json.dumps(state["next"], ensure_ascii=False) + "\n", encoding="utf-8")
        paths.append(owed)
    else:
        owed.unlink(missing_ok=True)
    return paths


def describe(state: Mapping[str, Any], *, apart_from: Sequence[Mapping[str, Any]] | None = None) -> str:
    """Counts, positions and sizes only.

    `apart_from`: the rows of an earlier nights file. The nights not in it (by session and
    first position) are counted apart: the counter's new nights, whatever their place in time.
    """
    plan, corrections, dropped = state["nights"], state["corrections"], state["dropped"]
    characters = sum(night["chars"] for night in plan)
    by_session: dict[str, int] = {}
    for night in plan:
        by_session[night["session"]] = by_session.get(night["session"], 0) + 1
    lines = [
        f"{state['group']}: {len(plan)} nights in {len(by_session)} sessions ("
        + ", ".join(f"{label} {count}" for label, count in sorted(by_session.items()))
        + f"); the review asks hold {characters:,} characters of the sessions in all, and each also "
        f"carries up to {state.get('set_max', SET_MAX)} lessons of at most {LESSON_MAX} characters.",
        "  sizes in night order: " + ", ".join(f"{night['chars']:,}" for night in plan) + ".",
        f"  reviewed {state['reviewed']} of {len(plan)} nights.",
    ]
    if state["reviewed"]:
        repeats = sum(1 for row in corrections if row["repeats"] is not None)
        lines += [
            f"  {len(corrections)} corrections ({sum(1 for row in corrections if row['steer'])} typed into "
            f"a running turn); {sum(1 for row in corrections if row['step'] is not None)} name the agent "
            f"step they are about; {len(state['lessons'])} lessons in all, {len(state['kept'])} in the "
            f"set now; {repeats} corrections say a kept lesson again "
            f"({sum(1 for row in corrections if row['repeats'] is not None and row['step'] is not None)} of "
            "them with a step).",
            f"  left out: {dropped['unreadable']} answers with no list to read; {dropped['at']} corrections "
            f"not at a person's message of that night; {dropped['step']} steps and {dropped['repeats']} "
            "lesson numbers that do not fit (the correction is kept without them).",
        ]
    if apart_from is not None:
        old = {(str(row.get("session")), row.get("first")) for row in apart_from}
        late = {night["night"] for night in plan if (night["session"], night["first"]) not in old}
        rows = [row for row in corrections if row["night"] in late]
        again = [row for row in rows if row["repeats"] is not None]
        lines.append(
            f"  in the {len(late)} nights that are not in the --apart-from file "
            f"({sum(1 for night in plan[: state['reviewed']] if night['night'] in late)} reviewed): "
            f"{len(rows)} corrections; {len(again)} say a kept lesson again "
            f"({sum(1 for row in again if row['step'] is not None)} of them with a step)."
        )
    waiting = state.get("waiting", 0)
    if state["next"] is not None:
        lines.append(
            f"  next ask: {state['next']['case']} ({len(state['next']['prompt']):,} characters). "
            "Answer it, add the line to the answers file, and run this again."
        )
    elif not waiting:
        lines.append(f"  all {len(plan)} nights are reviewed.")
    if waiting:
        lines.append(
            f"  {waiting} nights wait: the first of them is still open (an event in the gap before "
            "--as-of, or no time), and the ones after it keep the order."
        )
        if state["next"] is None:
            lines.append(f"  every closed night is reviewed ({state['reviewed']} of {len(plan)}).")
    return "\n".join(lines)
