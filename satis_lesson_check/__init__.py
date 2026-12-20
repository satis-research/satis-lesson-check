"""Satis lesson check: a Hermes Agent plugin. Off by default; see README.md beside this file.

Before a tool call runs, the check asks a model once whether the planned step goes against one of the
person's standing lessons; if the answer names another step, `block` mode stops the call with a
message the model sees. The decision is in `core.py` (standard library only). This file is the glue:
every harness name it uses is looked up inside a function and guarded, so the package imports
without the harness, and every assumption about the harness sits in one adapter below.
"""

import contextlib
import importlib.util
import os
import sys
from pathlib import Path
from typing import Any

NAME = "satis_lesson_check"
SETTINGS = (
    "mode",
    "lessons_file",
    "gate",
    "history_chars",
    "model",
    "task",
    "timeout_seconds",
    "max_checks_per_turn",
    "max_checks_per_day",
    "log_file",
    "state_db",
    "agent",
    "place",
    "place_sections",
    "place_order",
    "place_hold_out",
    "place_where",
    "place_skip_platforms",
)
#: Environment variable names read when the plugin's config has no value for a setting.
ENV = {key: "SATIS_LESSON_CHECK_" + key.upper() for key in SETTINGS}
#: Settings the harness will not read from the plugin's config: `ctx.get_config` refuses the reserved
#: roots `model`, `plugins`, `security` and `settings` with a logged `ValueError` (read in the harness
#: source). These come from the environment variable only.
ENV_ONLY = frozenset({"model"})


def _core() -> Any:
    """`core.py` beside this file, whether the harness loaded this folder as a package or not."""
    with contextlib.suppress(ImportError):
        from . import core

        return core
    name = NAME + "_core"
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name("core.py"))
    if spec is None or spec.loader is None:
        raise ImportError("core.py cannot be loaded")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def _read_settings(ctx: Any) -> dict[str, Any]:
    """ADAPTER: `ctx.get_config(key, default)`, which reads `plugins.entries.<id>.settings.<key>`
    (checked in the harness source, 2026-12-12), then the environment variable named in `ENV`.
    Keys in `ENV_ONLY` are never asked of the config."""
    found: dict[str, Any] = {}
    get = getattr(ctx, "get_config", None)
    for key in SETTINGS:
        value = None
        if callable(get) and key not in ENV_ONLY:
            try:
                value = get(key, None)
            except Exception:  # an older harness without plugin settings
                value = None
        if value is None or value == "":
            value = os.environ.get(ENV[key])
        if value is not None and value != "":
            found[key] = value
    return found


def _hermes_home() -> Path | None:
    """ADAPTER: `hermes_constants.get_hermes_home()` (the public plugin guide), else `HERMES_HOME`."""
    try:
        from hermes_constants import get_hermes_home  # type: ignore[import-not-found]

        return Path(get_hermes_home())
    except Exception:
        home = os.environ.get("HERMES_HOME")
        return Path(home) if home else None


def _default_paths() -> tuple[Path | None, Path | None]:
    """ADAPTER: the session database is `<home>/state.db` (public session-storage page); the log
    goes under `<home>/plugin-data/<plugin>/`, where the plugin guide puts a plugin's runtime state."""
    home = _hermes_home()
    if home is None:
        return None, None
    return home / "state.db", home / "plugin-data" / NAME / "checks.jsonl"


def _register_task(ctx: Any, task: str) -> bool:
    """ADAPTER: `ctx.register_auxiliary_task(key, *, display_name, description, defaults=None,
    inherit_from=None)` (checked in the harness source, 2026-12-12); `False` without it."""
    register = getattr(ctx, "register_auxiliary_task", None)
    if not callable(register):
        return False
    try:
        register(task, display_name="Satis lesson check", description="A second look at a planned tool call.")
    except Exception:
        return False
    return True


def _text_of(result: Any) -> Any:
    if isinstance(result, str) or result is None:
        return result
    text = getattr(result, "text", None)
    if isinstance(text, str):
        return text
    with contextlib.suppress(AttributeError, IndexError, KeyError, TypeError):
        return result.choices[0].message.content
    with contextlib.suppress(AttributeError, IndexError, KeyError, TypeError):
        return result["choices"][0]["message"]["content"]
    return None


def _asker(ctx: Any, settings: Any, task_registered: bool) -> Any:
    """ADAPTER: one model call. `ctx.llm.complete(messages, *, provider, model, temperature, max_tokens,
    timeout, agent_id, profile, purpose, task)` returning `PluginLlmCompleteResult` with `.text`
    (checked in the harness source, 2026-12-12). `task=` must be the key this plugin registered;
    `model=` is refused unless the operator grants the `llm.model_override` capability (legacy path:
    `plugins.entries.<id>.llm.allow_model_override`); the refusal is then a `model_error`, and the
    call runs. A harness without `ctx.llm` is older than the manifest's `requires_hermes`: the
    check is then a `model_error` and the call runs (no private harness import is tried).

    The harness's source lets a plugin route through a task slot it registered itself with no
    capability (read 2026-12-14); `llm.task_override` is for the built-in slots, which this plugin
    never names. Should a harness refuse the slot all the same (a `PermissionError`, which
    `PluginLlmTrustError` is), the question is asked once more without `task=`, so it goes to the
    active model, and the slot is not tried again in this process; the log row then carries
    `task_refused`. A refused `model=` is not retried: the person chose that model, so the check
    does not quietly use another."""

    def ask(prompt: str, timeout: float) -> Any:
        messages = [{"role": "user", "content": prompt}]
        llm = getattr(ctx, "llm", None)
        if llm is None or not callable(getattr(llm, "complete", None)):
            raise RuntimeError("this harness has no ctx.llm")
        kwargs: dict[str, Any] = {"messages": messages, "timeout": timeout, "purpose": NAME}
        if settings.model:
            kwargs["model"] = settings.model
        if task_registered and not ask.task_refused:  # type: ignore[attr-defined]
            try:
                return _text_of(llm.complete(**kwargs, task=settings.task))
            except PermissionError:
                if settings.model:
                    raise
                ask.task_refused = True  # type: ignore[attr-defined]
        return _text_of(llm.complete(**kwargs))

    ask.task_refused = False  # type: ignore[attr-defined]
    return ask


#: The section's names, tried in this order: the harness gives the shared room to sections sorted by
#: name, so the first sorts early; the second is for a harness that refuses a name starting with a digit.
SECTION_IDS = ("00_satis_lessons", "satis_lessons")
#: The second section's names (`place_sections: 2`), in the same order; only a name that sorts after
#: the first section's registered name is tried, so the two are always rendered in their order.
SECOND_SECTION_IDS = ("01_satis_lessons", "satis_lessons_2")
SECTION_MAX = 4000  # the harness's own limit for one section; the block is built under `core.PLACE_MAX`


def _register_section(ctx: Any, placer: Any, names: tuple[str, ...] = SECTION_IDS) -> str:
    """ADAPTER: `ctx.register_system_prompt_section(id, content, position="after_memory",
    max_chars=...)` (read in the harness source, 0.23.6 and 0.21.6, 2026-12-14; the first section
    run on a real 0.23.6, the second not): `content` may be a callable given the session's
    details; it is called once for a new session (not again on a later turn or a resumed process)
    and, by the source, again after a compaction; its text is kept in that session's system
    prompt. A section over `max_chars` (4,000 at most) is left out whole, which is why the block is
    built smaller. Sections are rendered in the order of their ids; one that does not fit in the
    8,000 characters all plugins share is left out whole. The harness catches a callback's error
    and leaves that section out, so the callback (`core.Placer`) never raises.

    The name that was registered; `""` when the harness has no such call or refused every name."""
    register = getattr(ctx, "register_system_prompt_section", None)
    if not callable(register):
        return ""
    for section in names:
        for more in ({"position": "after_memory", "max_chars": SECTION_MAX}, {}):
            try:
                register(section, placer, **more)
            except Exception:  # noqa: S112 - a refused name or argument: try the next form
                continue
            return section
    return ""


def register(ctx: Any) -> None:
    """The harness's entry point: read the settings and add the hook.

    The hook the manifest declares is always registered, so what registers equals what is declared;
    with the mode `off` the callback returns at its first line (no file read, no model call, no
    log) and no auxiliary task slot is added.

    With `place: on`, one system-prompt section is registered too: the person's kept lessons, for
    each new session (`core.Placer`). With `place` off (the default) no section is registered, so
    the harness has nothing of this plugin's to render or to report as empty. When the harness has
    no such call, or refuses the section, one row in `starts.jsonl` says so (`no_section_call`).

    With `place_sections: 2` as well, a second section follows the first (`01_satis_lessons`): the
    kept lessons the first had no room for. It is registered only when the first was."""
    core = _core()
    settings = core.settings_from(_read_settings(ctx))
    db_path, log_file = _default_paths()
    task_registered = settings.mode != "off" and _register_task(ctx, settings.task)
    checker = core.Checker(
        settings, _asker(ctx, settings, task_registered), db_path=db_path, log_file=log_file
    )
    ctx.register_hook("pre_tool_call", checker)
    if settings.place == "on":
        placer = core.Placer(settings, log_file=log_file)
        first = _register_section(ctx, placer)
        if not first:
            with contextlib.suppress(Exception):
                placer._log({"agent": settings.agent, "code": "no_section_call", "lessons": 0, "section": 1})
        elif settings.place_sections == 2:
            more = core.Placer(settings, log_file=log_file, section=2)
            names = tuple(name for name in SECOND_SECTION_IDS if name > first)
            if not _register_section(ctx, more, names):
                with contextlib.suppress(Exception):
                    more._log(
                        {"agent": settings.agent, "code": "no_section_call", "lessons": 0, "section": 2}
                    )
