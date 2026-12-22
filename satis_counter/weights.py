"""One rule for weighing tokens by price: each kind of token by its list-price ratio to fresh input.

Every token counts alike in a token count, but the kinds are not priced alike: a cache read lists at
a tenth of a fresh input token or less, a cache write at 1.25 times, output at about 5 times. The token
page and `saved` state a cut or a before/after in tokens and, beside it, weighed by this rule, as a
share of the home's cost. A cache read is weighed by its model's own ratio when the price page lists
one (`CACHE_READ_BY_MODEL`), else at 0.1; no price file, no money.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

#: The weight of each kind of token: its list-price ratio to a fresh input token (the defaults).
WEIGHTS = {"input": 1.0, "cache_write": 1.25, "cache_read": 0.1, "output": 5.0}
#: A cache write kept for an hour lists at 2 times fresh input (the 1.25 above is one kept for 5 minutes; the
#: same price page as below, read 2026-12-21). Only Claude Code's session files say how long a write is kept.
WRITE_ONE_HOUR = 2.0
#: In a usage given to `weighted`: how many of its cache-write tokens are kept for an hour.
HOUR = "cache_write_one_hour"
#: The same four kinds as Claude Code's session files name them.
CLAUDE_KEYS = {
    "input_tokens": "input",
    "cache_creation_input_tokens": "cache_write",
    "cache_read_input_tokens": "cache_read",
    "output_tokens": "output",
}
#: A cache read's ratio to fresh input on the models whose price page lists another than 0.1. From the
#: provider's public price page (https://platform.claude.com/docs/en/about-claude/pricing), read 2026-12-21.
CACHE_READ_BY_MODEL = (
    ("claude-fable-5-1", 0.025),
    ("claude-fable-5-2", 0.025),
    ("claude-mythos-5-1", 0.025),
    ("claude-mythos-5-2", 0.025),
    ("claude-opus-5-5", 0.05),
    ("claude-opus-5-6", 0.05),
    ("claude-sonnet-5-5", 0.05),
    ("claude-sonnet-5-6", 0.05),
)
#: A model whose every token is priced higher when one request's prompt is above a size: (model, prompt
#: tokens, factor). From the same price page, read 2026-12-21.
LONG_PROMPT_BY_MODEL = (("claude-haiku-5-5", 100_000, 5.0),)
_TABLE = tuple(name for name, _r in CACHE_READ_BY_MODEL) + tuple(name for name, *_ in LONG_PROMPT_BY_MODEL)
_PROMPT = ("input", "cache_write", "cache_read")


def family(model: Any) -> str | None:
    """The table name a model's name falls under, else None. The name is lower-cased, cut to what follows
    its last `/`, and each `.` read as `-`; a table name matches when the name starts with it and the next
    character is not a digit, or the name ends: `claude-fable-5-2-20261101` falls under `claude-fable-5-2`,
    `claude-fable-5-20260601` under none."""
    if not isinstance(model, str) or not model:
        return None
    name = model.lower().rsplit("/", 1)[-1].replace(".", "-")
    found = None
    for table in _TABLE:
        matches = name.startswith(table) and not name[len(table) : len(table) + 1].isdigit()
        if matches and (found is None or len(table) > len(found)):
            found = table
    return found


def cache_read_weight(model: Any = None) -> float:
    """A cache read's weight on this model: its own ratio when the price page lists one, else 0.1."""
    return dict(CACHE_READ_BY_MODEL).get(family(model) or "", WEIGHTS["cache_read"])


def _count(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value or value < 0:
        return 0.0
    return float(value)


def _kinds(usage: Mapping[str, Any]) -> dict[str, float]:
    out = dict.fromkeys(WEIGHTS, 0.0)
    for key, value in usage.items():
        kind = key if key in WEIGHTS else CLAUDE_KEYS.get(key)
        if kind is not None:
            out[kind] += _count(value)
    return out


def prompt_factor(usage: Mapping[str, Any], model: Any = None) -> float:
    """For one call: the factor its model's price puts on every token when the call's prompt (input +
    cache write + cache read) is above the model's size in `LONG_PROMPT_BY_MODEL`; else 1."""
    if not isinstance(usage, Mapping):
        return 1.0
    name = family(model)
    for table, size, factor in LONG_PROMPT_BY_MODEL:
        if name == table:
            kinds = _kinds(usage)
            return factor if sum(kinds[k] for k in _PROMPT) > size else 1.0
    return 1.0


def weighted(usage: Mapping[str, Any], model: Any = None, *, one_call: bool = False) -> float:
    """The tokens of one usage weighed by `WEIGHTS`, a cache read by its model's ratio
    (`cache_read_weight`). Takes the Hermes keys (`input`, `cache_write`, `cache_read`, `output`) and the
    Claude Code keys; a missing or non-numeric value counts 0. `HOUR`, a part of the cache writes already
    counted, adds what an hour costs above 5 minutes. With `one_call` (the usage is one call's,
    not a sum), the long-prompt step of `LONG_PROMPT_BY_MODEL` applies."""
    if not isinstance(usage, Mapping):
        return 0.0
    read = cache_read_weight(model)
    total = 0.0
    for key, value in usage.items():
        kind = key if key in WEIGHTS else CLAUDE_KEYS.get(key)
        if kind is not None:
            total += (read if kind == "cache_read" else WEIGHTS[kind]) * _count(value)
    total += (WRITE_ONE_HOUR - WEIGHTS["cache_write"]) * _count(usage.get(HOUR))
    return total * prompt_factor(usage, model) if one_call else total


def note(models: Iterable[Any] = (), *, one_call: bool = False) -> str:
    """Said once wherever a cost share is printed: the rule, with the ratios of the models seen."""
    names = {family(m) for m in models}
    ratios = sorted({r for name, r in CACHE_READ_BY_MODEL if name in names})
    read = f"cache read {WEIGHTS['cache_read']:g}"
    if ratios:
        listed = " / ".join(f"{r:g}" for r in ratios)
        read += f", or {listed} on the models whose price page lists that"
    out = (
        f"Cost shares weigh each token by its list-price ratio to fresh input ({read}, cache write "
        f"{WEIGHTS['cache_write']:g}, output {WEIGHTS['output']:g}). A share of cost, not your bill."
    )
    if one_call:
        for table, size, factor in LONG_PROMPT_BY_MODEL:
            if table in names:
                out += (
                    f" A {table} call with a prompt over {size:,} tokens is weighed {factor:g} times, "
                    "as it is priced."
                )
    return out


def share(part: float, whole: float) -> str:
    """A share in whole percent, "under 1%" when it rounds to 0 but is not 0."""
    if not whole:
        return "-"
    pct = 100 * part / whole
    if 0 < pct < 0.5:
        return "under 1%"
    return f"{round(pct)}%"
