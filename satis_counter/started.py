"""How a page was started, so that the commands it prints run the same way.

`uvx --from <the repository> satis-where` starts the page by an installed entry point and leaves no
folder behind: `python3.12 -m satis_counter.shadow` then finds no module. A page started so prints the
`uvx` form of each command; started from the folder, the `python3.12 -m` form.
"""

from __future__ import annotations

import sys
from pathlib import Path

REPOSITORY = "git+https://github.com/satis-research/satis-lesson-check"
#: The entry points (`pyproject.toml`) of the commands that print a command of this folder.
ENTRY_POINTS = ("satis-where", "satis-shadow")


def by_entry_point() -> bool:
    """Whether the file that was started is one of the installed entry points."""
    return Path(sys.argv[0] if sys.argv else "").name in ENTRY_POINTS


def command(module: str, rest: str) -> str:
    """The command that runs `satis_counter.<module>` with the arguments `rest`, whole, on one line."""
    if by_entry_point():
        return f"uvx --from {REPOSITORY} satis-{module} {rest}"
    return f"python3.12 -m satis_counter.{module} {rest}"
