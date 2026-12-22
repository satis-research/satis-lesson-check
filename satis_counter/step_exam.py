"""Reading the JSON-lines files the counter writes.

Vendored from Satis by the add-on's build: only what the nightly counter uses. Do not edit here.
"""

import json
import re
from pathlib import Path
from typing import Any

_CALL_LINE = re.compile(r"^\[tool call ([^\]\n]+)\] (.*)$", re.MULTILINE)


class StepExamError(ValueError):
    """An input that cannot be read as what it should be."""


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    found = []
    try:
        lines = Path(path).read_text(encoding="utf-8").split("\n")
    except OSError as error:
        raise StepExamError(f"{path}: cannot be read ({error.strerror})") from None
    for number, line in enumerate(lines, 1):
        if not line.strip():
            continue
        try:
            value = json.loads(line)
        except ValueError:
            raise StepExamError(f"{path}, line {number}: not JSON") from None
        if not isinstance(value, dict):
            raise StepExamError(f"{path}, line {number}: not an object")
        found.append(value)
    return found


def real_step(text: str) -> dict[str, Any]:
    """The step an assistant event shows, from the importer's rendering (its first call)."""
    match = _CALL_LINE.search(text)
    if match is None:
        return {"tool": None}
    arguments: Any = match.group(2)
    try:
        arguments = json.loads(arguments)
    except ValueError:
        arguments = {}
    return {"tool": match.group(1), "arguments": arguments if isinstance(arguments, dict) else {}}
