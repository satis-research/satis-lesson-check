"""One rule for weighing tokens by price: each kind of token by its list-price ratio to fresh input.

Every token counts alike in a token count, but the kinds are not priced alike: a cache read lists at
about a tenth of a fresh input token, a cache write at 1.25 times, output at about 5 times. The token
page and `saved` state a cut or a before/after in tokens and, beside it, weighed by this rule, as a
share of the home's cost. The same ratios for every model; no price file, no money.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

#: The weight of each kind of token: its list-price ratio to a fresh input token.
WEIGHTS = {"input": 1.0, "cache_write": 1.25, "cache_read": 0.1, "output": 5.0}
#: The same four kinds as Claude Code's session files name them.
CLAUDE_KEYS = {
    "input_tokens": "input",
    "cache_creation_input_tokens": "cache_write",
    "cache_read_input_tokens": "cache_read",
    "output_tokens": "output",
}
#: Said once wherever a cost share is printed.
NOTE = (
    "Cost shares weigh each token by its list-price ratio to fresh input (cache read 0.1, cache write "
    "1.25, output 5), the same for every model. A share of cost, not your bill."
)


def _count(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value or value < 0:
        return 0.0
    return float(value)


def weighted(usage: Mapping[str, Any]) -> float:
    """The tokens of one usage weighed by `WEIGHTS`. Takes the Hermes keys (`input`, `cache_write`,
    `cache_read`, `output`) and the Claude Code keys; a missing or non-numeric value counts 0."""
    if not isinstance(usage, Mapping):
        return 0.0
    total = 0.0
    for key, value in usage.items():
        kind = key if key in WEIGHTS else CLAUDE_KEYS.get(key)
        if kind is not None:
            total += WEIGHTS[kind] * _count(value)
    return total


def share(part: float, whole: float) -> str:
    """A share in whole percent, "under 1%" when it rounds to 0 but is not 0."""
    if not whole:
        return "-"
    pct = 100 * part / whole
    if 0 < pct < 0.5:
        return "under 1%"
    return f"{round(pct)}%"
