"""The nightly counter: counts the corrections in an agent's stored sessions and the lessons said again.

Run it once a night: `python3.12 -m satis_counter --dir <private folder>` (see `nightly.py`). Standard
library only; `session_import`, `step_exam` and `review_exam` are vendored copies of the Satis modules.
"""
