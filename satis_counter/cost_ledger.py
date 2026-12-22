"""Runs priced by class of call: where an agent's money went, from counts.

Vendored from Satis by the add-on's build: only what the nightly counter uses. Do not edit here.
"""

import json
import re
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from .token_cost import CLASSES, PriceSheet, TokenCostError, cost, tokens

METHOD = "cost-ledger-by-call-class-v1"


ANY_MODEL = "*"


OUTCOMES = ("work", "nothing")


#: The fewest runs of one job on each of two models before their means are set side by side.
MIN_RUNS_A_SIDE = 3


#: A count above this is no count of tokens or calls.
MOST = 10**15


_DAY = re.compile(r"\d{4}-\d\d-\d\d")


class CostLedgerError(ValueError):
    """A runs file that cannot be read; the message names the line and the field."""


def read_runs(path: Path, unread: list[int] | None = None) -> list[dict[str, Any]]:
    """The runs of one file. Only the members named in the module's text are kept. With `unread`, the
    number of each line that is no JSON object is added to it and the line is left out; without it, such
    a line is refused."""
    try:
        text = Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        raise CostLedgerError(f"{path}: cannot be read ({error})") from None
    runs = []
    for number, line in enumerate(text.split("\n"), start=1):
        if not line.strip():
            continue
        where = f"{path}, line {number}"
        try:
            row = json.loads(line)
        except ValueError:
            row = None
        if not isinstance(row, dict):
            if unread is None:
                raise CostLedgerError(f"{where}: not a JSON object")
            unread.append(number)
            continue
        kind = row.get("class")
        if not isinstance(kind, str) or not kind.strip():
            raise CostLedgerError(f'{where}: needs `class`, the class of call (for example "scheduled")')
        if not isinstance(row.get("usage"), dict):
            raise CostLedgerError(f"{where}: needs `usage`, an object of token counts")
        for name in ("job", "model"):
            if row.get(name) is not None and not isinstance(row[name], str):
                raise CostLedgerError(f"{where}: `{name}` must be a string when given")
        calls = row.get("calls", 1)
        if isinstance(calls, bool) or not isinstance(calls, int) or calls < 0:
            raise CostLedgerError(f"{where}: `calls` must be a whole number, not negative")
        outcome = row.get("outcome")
        if outcome is not None and outcome not in OUTCOMES:
            raise CostLedgerError(f'{where}: `outcome` is "work" or "nothing" when given')
        counted = row.get("in_harness_total")
        if counted is not None and not isinstance(counted, bool):
            raise CostLedgerError(f"{where}: `in_harness_total` is true or false when given")
        day = row.get("day")
        if day is not None and not (isinstance(day, str) and _DAY.fullmatch(day)):
            raise CostLedgerError(f"{where}: `day` is a date like 2026-12-01 when given")
        largest = row.get("largest_prompt")
        if largest is not None and (isinstance(largest, bool) or not isinstance(largest, int) or largest < 0):
            raise CostLedgerError(f"{where}: `largest_prompt` must be a whole number, not negative")
        try:
            usage = tokens({name: count for name, count in row["usage"].items() if count is not None})
        except TokenCostError as error:
            raise CostLedgerError(f"{where}: {error}") from None
        if max(calls, largest or 0, *usage.values()) > MOST:
            raise CostLedgerError(f"{where}: holds a count above {MOST:,}")
        runs.append(
            {
                "class": kind.strip(),
                "job": (row.get("job") or "").strip() or None,
                "model": row.get("model"),
                "calls": calls,
                "usage": usage,
                "outcome": outcome,
                "in_harness_total": counted,
                "day": day,
                "largest_prompt": largest,
                "session": row["session"] if isinstance(row.get("session"), str) else None,
            }
        )
    if not runs:
        raise CostLedgerError(f"{path}: holds no run")
    return runs


def _empty() -> dict[str, Any]:
    return {
        "runs": 0,
        "calls": 0,
        "tokens": 0,
        "prompt_tokens": 0,
        "largest_prompt": 0,
        "nanousd": 0,
        "unpriced_runs": 0,
    }


def _add(line: dict[str, Any], run: Mapping[str, Any], nano: int | None) -> None:
    line["runs"] += 1
    line["calls"] += run["calls"]
    line["tokens"] += sum(run["usage"][name] for name in CLASSES)
    line["prompt_tokens"] += sum(run["usage"][name] for name in CLASSES if name != "output")
    line["largest_prompt"] = max(line["largest_prompt"], run.get("largest_prompt") or 0)
    if nano is None:
        line["unpriced_runs"] += 1
    else:
        line["nanousd"] += nano


def report(runs: Iterable[Mapping[str, Any]], sheets: Mapping[str, PriceSheet]) -> dict[str, Any]:
    """The ledger. Money is nano-USD at the stated prices; a run on a model with no price is
    counted in runs, calls and tokens and left out of every sum of money (`unpriced_runs`)."""
    total = _empty()
    by_class: dict[str, dict[str, Any]] = {}
    by_class_model: dict[tuple[str, str], dict[str, Any]] = {}
    left_out: dict[str, dict[str, Any]] = {}
    nothing: dict[tuple[str, str], dict[str, Any]] = {}
    told: dict[tuple[str, str], int] = {}
    job_model: dict[tuple[str, str], dict[str, dict[str, Any]]] = {}
    either = 0
    for run in runs:
        model = run["model"] or "(not recorded)"
        sheet = sheets.get(run["model"] or "") or sheets.get(ANY_MODEL)
        nano = cost([run["usage"]], sheet)["nanousd"] if sheet else None
        kind, job = run["class"], run["job"]
        _add(total, run, nano)
        _add(by_class.setdefault(kind, _empty()), run, nano)
        _add(by_class_model.setdefault((kind, model), _empty()), run, nano)
        if nano is not None and (run["in_harness_total"] is False or run["outcome"] == "nothing"):
            either += nano
        if run["in_harness_total"] is False:
            _add(left_out.setdefault(kind, _empty()), run, nano)
        key = (kind, job or "(no job named)")
        if run["outcome"] is not None:
            told[key] = told.get(key, 0) + 1
        if run["outcome"] == "nothing":
            _add(nothing.setdefault(key, _empty()), run, nano)
        if job and nano is not None and run["calls"]:
            _add(job_model.setdefault((kind, job), {}).setdefault(model, _empty()), run, nano)
    pairs = []
    for (kind, job), sides in sorted(job_model.items()):
        enough = {model: side for model, side in sides.items() if side["runs"] >= MIN_RUNS_A_SIDE}
        if len(enough) >= 2:
            pairs.append(
                {
                    "class": kind,
                    "job": job,
                    "by_model": {
                        model: {
                            "runs": side["runs"],
                            "mean_tokens": side["tokens"] // side["runs"],
                            "mean_nanousd": side["nanousd"] // side["runs"],
                        }
                        for model, side in sorted(enough.items())
                    },
                }
            )

    def ranked(table: Mapping[Any, dict[str, Any]]) -> list[tuple[Any, dict[str, Any]]]:
        return sorted(table.items(), key=lambda item: (-item[1]["nanousd"], -item[1]["tokens"], str(item[0])))

    return {
        "method": METHOD,
        "total": total,
        "by_class": [{"class": kind, **line} for kind, line in ranked(by_class)],
        "by_class_and_model": [
            {"class": kind, "model": model, **line} for (kind, model), line in ranked(by_class_model)
        ],
        "left_out_of_harness_total": {
            "nanousd": sum(line["nanousd"] for line in left_out.values()),
            "by_class": [{"class": kind, **line} for kind, line in ranked(left_out)],
        },
        "bought_nothing": {
            "nanousd": sum(line["nanousd"] for line in nothing.values()),
            "by_job": [
                {"class": kind, "job": job, "runs_with_outcome": told[(kind, job)], **line}
                for (kind, job), line in ranked(nothing)
            ],
        },
        # A run in both lines is counted once here.
        "left_out_or_nothing_nanousd": either,
        "same_job_two_models": pairs,
        "min_runs_a_side": MIN_RUNS_A_SIDE,
    }
