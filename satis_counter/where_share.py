"""The page's numbers as a short block that is safe to paste in public: `satis_counter.where --share`.

At most 45 lines: how the home's tokens split (by who started the work, by kind of token, by model), its
scheduled jobs numbered by size with what their silent runs did, how many cuts the page offered and why it
left jobs out, and what it could not read. Nothing is sent: the person pastes the block or does not.

Every line is built from numbers and from the words of `WORDS`. A recorded name reaches no line: a
model is printed by its name in the price table of `weights`, never as recorded, and every other model is
summed as "another model". `check` reads the finished lines again and raises on any other word, so a
later change that lets a name through prints nothing instead.
"""

from __future__ import annotations

import collections
import importlib.metadata
import re
import sys
from pathlib import Path
from typing import Any

from . import where
from . import where_quiet as quiet
from . import where_read as rd
from .weights import CACHE_READ_BY_MODEL, LONG_PROMPT_BY_MODEL, WEIGHTS, cache_read_weight, family, weighted

SCHEMA = "share/1"
#: At most this many jobs get a line of their own; the rest are one line.
JOBS = 10
ANOTHER = "another model"
#: The four kinds of token (the keys of a row's usage) in the block's words.
TOKEN_KINDS = {
    "input": "fresh input",
    "cache_write": "cache written",
    "cache_read": "cache read",
    "output": "output",
}
HOLDS = "Numbers only: no job name, no path, no text. Jobs are numbered by size."
PASTE = (
    "Paste this block as it is. Read it first if you like: every line is a count, a share or one of our "
    "own words."
)
FAILED = "The block could not be built safely on this home; nothing was printed."
#: The model names of the price table: the only model names a line may hold.
MODELS = tuple(dict.fromkeys(row[0] for row in (*CACHE_READ_BY_MODEL, *LONG_PROMPT_BY_MODEL)))
#: Every word a line may hold beside a number and a name of `MODELS`. Written out by hand and never made
#: from the lines: a new word in a line needs a new word here, or `check` raises.
LISTED = """
satis-where share/1 version not known day days agent agents read
Numbers only no job name path text Jobs are numbered by size
Home tokens a Below each part its share of and cost weighted list price
who started the work you typing handed on scheduled its own
kind token fresh input cache written output model another
jobs live now ran in these runs silent acted seen failed other
cuts offered as cut add_pre_check tighten_pre_check smaller_model spoke_lately
not_read shadow_silences shadow_skips_none silent_work too_few ends_soon mostly_fails
Could be logs files with outcome
Up to may older sessions that began before whole counted reviews
Paste this block it is Read first if like every line count or one our words
"""
WORDS = frozenset(LISTED.split())
#: A number as the block writes it: thousands grouped, so a long id made of digits is none.
NUMBER = re.compile(r"<?\d{1,3}(?:,\d{3})*(?:\.\d)?[kM]?%?", re.ASCII)
VERSION = re.compile(r"\d{1,3}\.\d{1,3}\.\d{1,3}", re.ASCII)


class ShareError(ValueError):
    """A line that may hold something of the home; the message never says what."""


def check(lines: list[str]) -> None:
    """Raise when a line holds anything but numbers, the words of `WORDS` and the names of `MODELS`."""
    for number, line in enumerate(lines, start=1):
        for token in line.split(" "):
            word = token.strip("(),:;.")
            if word and not (
                word in WORDS or word in MODELS or NUMBER.fullmatch(word) or VERSION.fullmatch(word)
            ):
                raise ShareError(f"line {number} holds a word that is not on the list")


def version() -> str:
    """The add-on's version: from the plugin's manifest beside this package (a copy of the folder), else
    from the installed package (`uvx`), else "not known"."""
    manifest = Path(__file__).resolve().parent.parent / "satis_lesson_check" / "plugin.yaml"
    try:
        found = re.search(r'(?m)^version:\s*"?([^"\s]+)"?\s*$', manifest.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError):
        found = None
    try:
        text = found[1] if found else importlib.metadata.version("satis-lesson-check")
    except importlib.metadata.PackageNotFoundError:
        text = ""
    return text if VERSION.fullmatch(text) else "not known"


def amount(x: float) -> str:
    """Tokens as the page writes them, the thousands of a very large number grouped."""
    return f"{x / 1e6:,.1f}M" if x >= 1e9 else where.short(x)


def part(piece: float, whole: float) -> str:
    return where.pct(piece, whole) if whole else "0%"


def plural(n: int, word: str) -> str:
    return f"{n:,} {word}{'s' * (n != 1)}"


def block(page: Any) -> list[str]:
    """The block's lines, checked. The counts are those of the page's `--json` object; what that object
    does not hold (the kinds of token, the models, the cost shares) is added up from the rows the page has
    already read. The home is not read again."""
    doc = page.data()
    days, totals = doc["days"], doc["totals"]
    lines = [
        f"satis-where {SCHEMA}, version {version()}: {plural(days, 'day')}, "
        f"{plural(totals['agents_read'], 'agent')} read, {totals['agents_not_read']:,} not read",
        HOLDS,
        f"Home: {amount(totals['tokens'] / days)} tokens a day. Below: each part a day, its share of tokens "
        "and of cost",
        "(cost: tokens weighted by list price).",
        *older(doc),
        *split(page, doc),
        *jobs(page, days),
        *cuts(doc),
        *unread(doc),
        *where.wrapped(PASTE, "", ""),
    ]
    check(lines)
    return lines


def older(doc: dict[str, Any]) -> list[str]:
    """How much of the home's tokens may be older than these days; no line when none is."""
    tokens, total = doc["totals"]["may_be_older"], doc["totals"]["tokens"]
    if not tokens:
        return []
    return [
        f"Up to {rd.at_most(tokens, total)} of these tokens may be older: sessions that began before "
        "these days are counted whole."
    ]


def split(page: Any, doc: dict[str, Any]) -> list[str]:
    """The home's tokens by who started the work, by kind of token and by model."""
    found, days, total = page.found, doc["days"], doc["totals"]["tokens"]
    who_cost: dict[str, float] = collections.defaultdict(float)
    kinds: dict[str, float] = collections.defaultdict(float)
    kinds_cost: dict[str, float] = collections.defaultdict(float)
    models: dict[str, float] = collections.defaultdict(float)
    models_cost: dict[str, float] = collections.defaultdict(float)
    for p in found.read:
        for r in p["rows"]:
            cost = weighted(r["usage"], r.get("model"))
            who_cost[rd.column(p, r)] += cost
            name = family(r.get("model")) or ANOTHER
            models[name] += rd.tokens(r)
            models_cost[name] += cost
            for kind in TOKEN_KINDS:
                n = int(r["usage"].get(kind) or 0)
                kinds[kind] += n
                weight = cache_read_weight(r.get("model")) if kind == "cache_read" else WEIGHTS[kind]
                kinds_cost[kind] += n * weight

    def shares(tokens: float, cost: float) -> list[str]:
        return [part(tokens, total), part(cost, found.weighted)]

    body = []
    for key, column in zip(where.KIND_KEYS, rd.COLUMNS, strict=True):
        n = sum(row[key] for row in doc["by_kind"])
        body.append([where.HEADS[column], amount(n / days), *shares(n, who_cost[column])])
    body.append(["by kind of token", "a day", "tokens", "cost"])
    for kind, word in TOKEN_KINDS.items():
        body.append([word, amount(kinds[kind] / days), *shares(kinds[kind], kinds_cost[kind])])
    if set(models) - {ANOTHER}:  # one line that says "another model 100%" says nothing
        body.append(["by model", "", "tokens", "cost"])
        for name in sorted(models, key=lambda name: (name == ANOTHER, -models[name], name)):
            body.append([name, "", *shares(models[name], models_cost[name])])
    return where.table(["by who started the work", "a day", "tokens", "cost"], body)


def jobs(page: Any, days: int) -> list[str]:
    """The scheduled jobs: how many are live and how many ran, the largest one by one, the rest as one."""
    found = page.found
    live = sum(job["status"] == "live" for p in found.read for job in (p["jobs"] or {}).values())
    every = sorted(found.jobs, key=lambda j: (-j["tokens"], j["profile"]["number"], j["id"]))
    if not every:
        return [f"scheduled jobs: {live:,} live" + (", 0 ran in these days" if live else "")]

    def row(label: str, some: list[dict[str, Any]]) -> list[str]:
        did = collections.Counter(run["did"] for j in some for run in j["runs"])
        counts = (
            sum(j["count"] for j in some),
            sum(j["outcomes"]["said nothing"] for j in some),
            *(did[kind] for kind in (quiet.QUIET, quiet.ACTED, quiet.UNSEEN)),
            sum(j["outcomes"]["failed"] for j in some),
        )
        cost = part(sum(j["weighted"] for j in some), found.weighted)
        return [label, *(f"{n:,}" for n in counts), amount(sum(j["tokens"] for j in some) / days), cost]

    whole = row("", every)
    body = [row(f"job {number}", [j]) for number, j in enumerate(every[:JOBS], start=1)]
    if rest := every[JOBS:]:
        body.append(row(f"other {plural(len(rest), 'job')}", rest))
    return [
        f"scheduled jobs: {live:,} live now, {sum(j['count'] > 0 for j in every):,} ran in these days, "
        f"{whole[-2]} tokens a day, {whole[-1]} of cost (with reviews)",
        *where.table(
            ["", "runs", "silent", "only read", "acted", "not seen", "failed", "a day", "cost"], body
        ),
    ]


def listed(names: list[str]) -> str:
    """The count of each name in brackets, the most first; "" without one."""
    counts = collections.Counter(names)
    order = sorted(counts, key=lambda name: (-counts[name], name))
    return f" ({', '.join(f'{name} {counts[name]:,}' for name in order)})" if order else ""


def cuts(doc: dict[str, Any]) -> list[str]:
    """How many cuts the page offered, by kind, and how many jobs it did not offer, by reason: the words of
    the `--json` object."""
    offered, left, spoke = doc["cuts"], doc["not_offered"], doc["spoke_lately"]
    text = f"jobs not offered as a cut: {len(left):,}{listed([item['reason'] for item in left])}"
    if spoke:
        text += f"; spoke_lately {len(spoke):,}"
    return [
        f"cuts offered: {len(offered):,}{listed([cut['kind'] for cut in offered])}",
        *where.wrapped(text),
    ]


def unread(doc: dict[str, Any]) -> list[str]:
    """What the page could not read, as far as the `--json` object says it."""
    read = [a for a in doc["agents"] if a["read"]]
    return [
        f"Could not be read: agents {doc['totals']['agents_not_read']:,}, "
        f"agent logs {sum(a['refused_24h'] is None for a in read):,}, "
        f"job files {sum(not a['jobs_file'] for a in read):,}, "
        f"runs with outcome not known {sum(j['no_reply_stored'] for j in doc['jobs']):,}"
    ]


def run(page: Any) -> int:
    """`--share`: the block on standard output, or one sentence on standard error and nothing else."""
    try:
        lines = block(page)
    except ShareError:
        print(FAILED, file=sys.stderr)
        return 1
    print("\n".join(lines))
    return 0
