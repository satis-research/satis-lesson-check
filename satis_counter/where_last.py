"""The record a page keeps for the next one, and the section "Since the last page".

With `--dir`, `satis_counter.where` keeps `<dir>/where/last.json`: per job of every profile whose
jobs file was read, a salted hash of the profile's name and the job's id, the job's short id (the
page's own), whether it has a pre-check, whether it runs in shadow, whether it is live, its runs and
tokens a day over the last 3 days and whether the page named it. No name and no full id are stored.
The record also holds a mark of the home (`HOME`): a salted hash of the resolved paths of the databases
the page was given, never a path. A record of another home is not compared, and the page says so; a
record written before the mark is compared when at least one of its jobs is in this home.
The next run with `--dir` reads it and says, of each job the last page named, whether it has since
gained a pre-check, been paused or been removed, and its tokens a day then and now. The record also
holds the tokens a day by who asked, so the second page of a home on which no job was named says what
changed too.

This module takes the page as an argument; it does not import `where` (`where` imports it).
"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import time
from datetime import date
from pathlib import Path
from typing import Any

from . import cost
from . import where_read as rd

FORMAT = "satis-where-last/1"
NAME = "last.json"
#: A record younger than this is kept as it is, so that two runs in a row keep the baseline.
KEEP = 86400
#: At most this many job lines under the heading.
SHOWN = 4
HEX16 = frozenset("0123456789abcdef")
CORRUPT = "corrupt"
#: What a record may also hold (an earlier version wrote none of it): the tokens a day by who asked.
USED = "used"
WHO = {
    "you_typing": (rd.YOU, "you typing"),
    "agents_for_agents": (rd.AGENTS, "handed on"),
    "scheduled": (rd.SCHEDULED, "scheduled"),
    "background": (rd.BACKGROUND, "on its own"),
}
#: Beside them, in a record of a later version still: of those tokens a day, how many may be older than its
#: days (`where_read.may_be_older`). From this share on, on either page, the comparison says so.
OLDER = "older"
OLDER_SHARE = 0.1
#: The mark of the home the record is of (an earlier version wrote none): see `mark`.
HOME = "home"
#: The page's last day: a page that ends before it is not set beside the record and does not replace it.
TO = "to"
#: Within `used`: which agents were read, as one salted hash (the same number can be other agents).
READ = "read"
TOP = {"format": str, "date": str, "written": int, "salt": str, "jobs": list}
ENTRY = {
    "key": str,
    "label": str,
    "pre_check": bool,
    "live": bool,
    "named": bool,
    "runs_a_day": float,
    "tokens_a_day": float,
}


def path_in(folder: Path) -> Path:
    return folder / NAME


def key(salt: str, profile: str, job: str) -> str:
    return hashlib.sha256(f"{salt}:{profile}:{job}".encode()).hexdigest()[:16]


def _hash(salt: str, parts: list[str]) -> str:
    return hashlib.sha256("\0".join([salt, *parts]).encode("utf-8", "surrogatepass")).hexdigest()[:16]


def mark(salt: str, page: Any) -> list[str]:
    """The home's mark, as two salted hashes: of where the page's homes are (a database given alone: where it
    is), and of which folders they are (device and inode). One of the two being the same is the same home:
    a folder typed in another letter case, or moved and named again, or made again at its place. The agents
    in it are no part of the mark: one more agent is the same home. Only the hashes are kept."""
    places = {str(p.get("home") or _resolved(p["db"])) for p in page.found.read + page.found.bad}
    return [_hash(salt, sorted(places)), _hash(salt, sorted(_which(place) for place in places))]


def _which(place: str) -> str:
    try:
        st = os.stat(place)
    except (OSError, ValueError):
        return place
    return f"{st.st_dev}:{st.st_ino}"


def _resolved(path: Path) -> str:
    try:
        return str(Path(path).resolve())
    except (OSError, RuntimeError, ValueError):
        return str(path)


def same_home(previous: dict[str, Any], page: Any) -> bool:
    """Whether the record is of the home this page reads: by its mark; a record without one (written
    before the mark) when at least one of its jobs is in this home, or when it names none: nothing then says
    that it is another's, and an agent without scheduled jobs keeps its comparison over the update."""
    if HOME in previous:
        return any(a == b for a, b in zip(previous[HOME], mark(previous["salt"], page), strict=True))
    if not previous["jobs"]:
        return True
    here = {e["key"] for e in entries(page, previous["salt"])}
    return any(then["key"] in here for then in previous["jobs"])


#: In place of the section, for a record of another home (`same_home`).
ANOTHER_HOME = (
    "Since the last page: that page was of another home (or of a database given alone), so nothing is "
    "compared. Give each its own --dir."
)


#: In its place too, for a page that ends before the last one did (`ends_before`).
ENDS_BEFORE = (
    "Since the last page: this page ends before that one did, so nothing is compared and that one is kept."
)


def ends_before(previous: dict[str, Any], page: Any) -> bool:
    """Whether this page's last day is before the record's (a record of an earlier version does not say)."""
    return TO in previous and page.w["end"].isoformat() < previous[TO]


def _hex16(value: Any) -> bool:
    return isinstance(value, str) and len(value) == 16 and set(value) <= HEX16


def _typed(value: Any, kind: type) -> bool:
    if kind is float:
        return isinstance(value, int | float) and not isinstance(value, bool) and value >= 0
    if kind is int:
        return isinstance(value, int) and not isinstance(value, bool)
    return isinstance(value, kind)


def _used_shaped(used: Any) -> bool:
    if not isinstance(used, dict) or set(used) - {OLDER, READ} != {"agents", "days", *WHO}:
        return False
    if READ in used and not _hex16(used[READ]):
        return False
    if not _typed(used.get(OLDER, 0.0), float):
        return False
    return _typed(used["agents"], int) and all(_typed(used[k], float) for k in ("days", *WHO))


def _shaped(record: Any, now: float) -> bool:
    if not isinstance(record, dict) or not set(TOP) <= set(record) <= set(TOP) | {USED, HOME, TO}:
        return False
    home = record.get(HOME, ["0" * 16] * 2)
    if not isinstance(home, list) or len(home) != 2 or not all(_hex16(h) for h in home):
        return False
    if not isinstance(record.get(TO, ""), str):
        return False
    if USED in record and not _used_shaped(record[USED]):
        return False
    if not all(_typed(record[k], kind) for k, kind in TOP.items()):
        return False
    if record["format"] != FORMAT or not _hex16(record["salt"]) or record["written"] > now:
        return False
    try:
        date.fromisoformat(record["date"])
    except ValueError:
        return False
    for entry in record["jobs"]:
        if not isinstance(entry, dict) or not set(ENTRY) <= set(entry) <= set(ENTRY) | {"shadow"}:
            return False
        if not all(_typed(entry[k], kind) for k, kind in ENTRY.items()):
            return False
        if not _hex16(entry["key"]) or not isinstance(entry.get("shadow", False), bool):
            return False
    return True


def read(folder: Path, now: float | None = None) -> dict[str, Any] | str | None:
    """The previous record: None when there is none, "corrupt" when it is not of the right shape."""
    now = time.time() if now is None else now
    path = path_in(folder)
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except (OSError, UnicodeDecodeError):
        return CORRUPT
    try:
        record = json.loads(text)
    except (ValueError, RecursionError):
        return CORRUPT
    return record if _shaped(record, now) else CORRUPT


def kept(previous: dict[str, Any] | str | None, now: float | None = None) -> bool:
    """Whether the previous record stays as it is (it is under a day old)."""
    if not isinstance(previous, dict):
        return False
    now = time.time() if now is None else now
    return now - previous["written"] < KEEP


def _named(page: Any) -> set[tuple[int, str]]:
    """The jobs named on the page: those of the cuts printed and those named under "Refused now"."""
    named = {(id(j["profile"]), j["id"]) for j in page.cut_jobs[: page.cuts_shown]}
    named |= {(id(j["profile"]), j["id"]) for j in page.found.jobs if id(j) in page.named}
    return named


def entries(page: Any, salt: str) -> list[dict[str, Any]]:
    """One entry for each job of each profile read whose jobs file was read; runs and tokens a day
    over the last 3 days (as the cuts count them)."""
    found = page.found
    since, until, days = page.recent
    ran = {(id(j["profile"]), j["id"]): j for j in found.jobs}
    named = _named(page)
    out = []
    for p in found.read:
        if p["jobs"] is None:
            continue
        spent: dict[str, int] = {}
        for r in p["rows"]:
            job = p["job_of"].get(r["sid"])
            if job is not None and since <= r["t"] < until:
                spent[job] = spent.get(job, 0) + rd.tokens(r)
        for job, info in sorted(p["jobs"].items()):
            j = ran.get((id(p), job))
            runs = sum(1 for f in j["runs"] if since <= f["t"] < until) if j is not None else 0
            out.append(
                {
                    "key": key(salt, p["name"], job),
                    "label": job[:8],
                    "pre_check": bool(info["gate"]),
                    "shadow": bool(info.get("shadow")),
                    "live": info["status"] == "live",
                    "named": (id(p), job) in named,
                    "runs_a_day": runs / days if days > 0 else 0.0,
                    "tokens_a_day": spent.get(job, 0) / days if days > 0 else 0.0,
                }
            )
    return out


def used(page: Any, salt: str) -> dict[str, Any]:
    """The tokens a day by who asked over the page's last 3 days, and of how many agents (and which)."""
    since, until, days = page.recent
    spent = dict.fromkeys(WHO, 0.0)
    names = {column: name for name, (column, _words) in WHO.items()}
    for p in page.found.read:
        for r in p["rows"]:
            if since <= r["t"] < until:
                spent[names[rd.column(p, r)]] += rd.tokens(r)
    a_day = {name: tokens / days if days > 0 else 0.0 for name, tokens in spent.items()}
    older = rd.may_be_older(page.found.read, since, until)[0] / days if days > 0 else 0.0
    read_ = _hash(salt, sorted(p["name"] for p in page.found.read))
    return {"agents": len(page.found.read), "days": round(days, 2), **a_day, OLDER: older, READ: read_}


def older_lines(then: dict[str, Any], now: dict[str, Any]) -> list[str]:
    """Said under the comparison when a tenth or more of either page's tokens may be older than its days: a
    session of weeks counts whole on the day of its last call, so it can come in or drop out between two
    pages while the use stays the same."""

    def share(used: dict[str, Any]) -> float | None:
        every = sum(used[k] for k in WHO)
        return None if OLDER not in used else used[OLDER] / every if every else 0.0

    was, is_ = share(then), share(now) or 0.0
    if max(was or 0.0, is_) < OLDER_SHARE:
        return []
    parts = (
        f"{rd.at_most(is_, 1)} of these now (then: not known)"
        if was is None
        else f"{rd.at_most(was, 1)} of these then and {rd.at_most(is_, 1)} now"
    )
    return [
        f"    Up to {parts} may be older than those days: a session",
        "    that began before them is counted whole, on the day of its last call. So a change here can be",
        "    an old session coming in or dropping out.",
    ]


def used_lines(then: dict[str, Any] | None, now: dict[str, Any], short: Any) -> list[str]:
    """The tokens a day by who asked, on the last page and on this one (a kind with none on both is
    left out). It is what was used, and no line calls a fall a saving."""
    if then is None:
        return []
    if then["agents"] != now["agents"]:
        return [
            f"  Tokens a day are not compared: the agents read were {then['agents']:,} then and "
            f"{now['agents']:,} now."
        ]
    if then.get(READ, now[READ]) != now[READ]:
        return ["  Tokens a day are not compared: the agents read now are not the ones read then."]

    def span(used: dict[str, Any]) -> str:
        return f"{used['days']:.2g} day{'s' * (used['days'] != 1)}"

    out = [f"  Tokens a day, the last {span(then)} then -> the last {span(now)} now:"]
    kinds = [
        f"{words} {short(then[k])} -> {short(now[k])}"
        for k, (_column, words) in WHO.items()
        if then[k] or now[k]
    ]
    every = f"all {short(sum(then[k] for k in WHO))} -> {short(sum(now[k] for k in WHO))}"
    out.append(f"    {'; '.join([*kinds, every])}.")
    out += older_lines(then, now)
    out.append("    This is what was used. Less is not a saving by itself: there may have been less to do.")
    return out


def lines(page: Any, short: Any) -> list[str]:
    """The section "Since the last page" (no line when there is no previous record). Ids only."""
    previous = page.previous
    if previous is None:
        return []
    if previous == CORRUPT:
        return ["Since the last page: its record could not be read; a new one is written."]
    if not same_home(previous, page):
        return [ANOTHER_HOME]
    if ends_before(previous, page):
        return [ENDS_BEFORE]
    heading = previous["date"] + ("; kept: under a day old" if kept(previous) else "")
    out = [f"Since the last page ({heading}):"]
    now = {e["key"]: e for e in entries(page, previous["salt"])}
    removable = not page.found.bad and all(p["jobs"] is not None for p in page.found.read)
    finished = {
        key(previous["salt"], p["name"], job)
        for p in page.found.read
        for job, info in (p["jobs"] or {}).items()
        if info["status"] == "finished"
    }
    changes: list[tuple[float, str, str, float, float]] = []
    in_shadow: list[str] = []
    for then in previous["jobs"]:
        if not then["named"]:
            continue
        current = now.get(then["key"])
        if current is not None and not then["pre_check"] and current["pre_check"]:
            what = "gained a pre-check"
        elif current is not None and then["live"] and not current["live"]:
            what = "has finished" if then["key"] in finished else "was paused"
        elif current is None and removable:
            what = "was removed"
        else:
            if current is not None and current["shadow"] and not then.get("shadow", False):
                in_shadow.append(then["label"])
            continue
        a_day = current["tokens_a_day"] if current is not None else 0.0
        changes.append((then["tokens_a_day"] - a_day, then["label"], what, then["tokens_a_day"], a_day))
    changes.sort(key=lambda c: (-c[0], c[1]))
    shown = changes[:SHOWN]
    for fall, label, what, before, after in shown:
        out.append(
            f"  job {label} {what}: {short(before)} -> {short(after)} tokens a day "
            f"({short(abs(fall))} {'more' if fall < 0 else 'less'})."
        )
    for label in sorted(in_shadow)[: SHOWN - len(shown)]:
        out.append(f"  job {label}: a pre-check runs in shadow; nothing is skipped yet.")
    if changes:
        total = sum(c[0] for c in changes)
        these = (
            "These changes" if len(changes) <= SHOWN else f"These {len(changes)} changes ({len(shown)} shown)"
        )
        out.append(f"  {these}: {short(abs(total))} tokens a day {'more' if total < 0 else 'less'}.")
    elif not in_shadow:
        if not any(then["named"] for then in previous["jobs"]):
            out.append("  No job was named on the last page.")
        elif removable:
            out.append(
                "  No job named on the last page gained a pre-check, was paused, has finished or was removed."
            )
        else:
            out.append(
                "  Whether the jobs named on the last page changed is not known: not all could be read."
            )
    if not kept(previous):
        out += used_lines(previous.get(USED), used(page, previous["salt"]), short)
    return out


def write(folder: Path, page: Any) -> bool:
    """Write the record after the page is printed, unless the previous one is under a day old (this
    home's or another's: another home's next page still finds its own). Returns whether it was written;
    an OSError is the caller's."""
    previous = page.previous
    if kept(previous):
        return False
    ours = isinstance(previous, dict) and same_home(previous, page)
    if ours and ends_before(previous, page):
        return False
    salt = previous["salt"] if ours else secrets.token_hex(8)
    written = time.time()
    record = {
        "format": FORMAT,
        "date": rd.local_day(written).isoformat(),
        "written": int(written),
        "salt": salt,
        "jobs": entries(page, salt),
        USED: used(page, salt),
        HOME: mark(salt, page),
        TO: page.w["end"].isoformat(),
    }
    path = path_in(folder)
    cost.replace_file(path.with_suffix(".tmp"), path, json.dumps(record, sort_keys=True) + "\n")
    return True
