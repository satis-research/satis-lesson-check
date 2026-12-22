"""The message `--ask N` of the token page prints: cut N handed to the person's own agent, in one paste.

    python3.12 -m satis_counter.where --home ~/.hermes --ask 1

Plain text in the person's voice, for the week the page's cut takes: write the pre-check, run it in
shadow, switch it on after the person's yes, record the cut, send the before/after page seven days later
(for a trade: the last three results, the yes, the record, the page). It is put together from the page's
own counts and fixed words: no model is called, nothing is sent, nothing is written. The job's full id is
in it, since the commands need it; the job's and the profile's name only with `--with-text`.
"""

from __future__ import annotations

import shlex
from pathlib import Path
from typing import Any

from . import shadow, started, where
from . import where_quiet as quiet
from .weights import share

#: On standard error, before the message.
HEAD = "A message for {agent}, from cut {n} of your page. No model wrote it. Read it before you send it."
TRADE = " This is a trade, not a saving."
#: A space inside something that must stay whole on its line (`where.wrapped` splits at plain spaces).
HARD = "\u00a0"
SLEEP, WAKE = (f'{{"wakeAgent":{HARD}{word}}}' for word in ("false", "true"))
#: From a clone the commands find the package only in its folder; the `uvx` forms run anywhere.
IN_FOLDER = (
    "Run the commands below in the folder of the add-on, satis-lesson-check (the one that holds "
    "satis_counter)."
)

#: Asked before anything is written: a cut on a job about to stop reads its ending as a saving.
ENDS = (
    "First, tell me: does this job end, or does anything pause it, in the next 14 days? If so, say when and "
    "stop here: a cut on a job that is about to stop cannot be measured."
)
#: The page knows that these runs sent nothing and only read; what else they did, only the agent can say.
LOOK_FIRST = (
    "Then look at what this job's silent runs did (files written, records kept, messages sent). Add the "
    "pre-check only if skipping them loses nothing; if it would lose something, tell me what and change "
    "nothing."
)
#: The cheapest pre-check is one the job's own instructions already state.
OWN_RULE = (
    "Then read the job's own instructions. If they already name when it should stay silent (dates, hours, a "
    "condition you can check without a model), the pre-check is that rule: write it as the script of step 1 "
    "and tell me which rule you used. Only if there is none, write a check of the kind step 1 describes."
)
OWN_RULE_TIGHTER = (
    "Then read the job's own instructions. If they already name when it should stay silent (dates, hours, a "
    "condition you can check without a model), the tighter pre-check of step 1 is that rule: write it as a "
    "script and tell me which rule you used. Only if there is none, tighten what the pre-check tests now."
)

#: A cut whose pre-check already runs in shadow: a second `wrap` would refuse, so only the rest is asked.
IN_SHADOW = (
    "A pre-check for this job already runs in shadow: write no other one and do not wrap it again. What is "
    "left is to read its report, and to switch it on if I say yes."
)


def home_given(page: Any, profile: dict[str, Any]) -> str:
    """The home that holds the profile, as the person gave it (`~/.hermes` when they gave none)."""
    for given in page.args.home or []:
        if where._resolved(Path(given).expanduser()) == profile["home"]:
            return given
    return "~/.hermes"


def quoted(path: str) -> str:
    """A path as a shell takes it, a leading `~/` left for the shell to read."""
    if path == "~":
        return path
    return "~/" + shlex.quote(path[2:]) if path[:2] == "~/" and path[2:] else shlex.quote(path)


def scripts_folder(profile: dict[str, Any], home: str, with_text: bool) -> str:
    """Where Hermes runs a job's script from: the `scripts` folder of the job's own profile, and nowhere
    else. A named profile's path holds its name, so without --with-text it is said in words."""
    if profile["cli"] == "":
        return quoted(home.rstrip("/") + "/scripts")
    if with_text and where.PROFILE_ID.fullmatch(profile["cli"] or ""):
        return quoted(f"{home.rstrip('/')}/profiles/{profile['cli']}/scripts")
    return "the scripts folder of the profile this job belongs to"


def head(item: dict[str, Any], n: int, with_text: bool) -> str:
    """The line for standard error."""
    line = HEAD.format(agent=where.agent(item["job"]["profile"], with_text), n=n)
    return line + (TRADE if item["kind"] == "smaller_model" else "")


def message(page: Any, item: dict[str, Any], home: str | None = None) -> str:
    """The whole message for one cut of the page (an item of `where.cut_items`). `home`: the home its
    commands name, when it is not the one the page was given (the sample's)."""
    j, trade = item["job"], item["kind"] == "smaller_model"
    given = home or home_given(page, j["profile"])
    folders = f"--home {quoted(given)} --dir {shadow.DEFAULT_DIR}"
    scripts = scripts_folder(j["profile"], given, page.args.with_text)
    what = "model" if trade else "gate"
    note = started.command("saved", f"note {folders} --job {j['id'][:8]} --what {what}")
    saved = started.command("saved", folders)
    out: list[str] = []

    def say(text: str) -> None:
        out.extend(line.replace(HARD, " ") for line in where.wrapped(text, "", ""))

    def step(n: int, before: str, command: str = "", after: str = "") -> None:
        out.append("")
        say(f"Step {n}: {before}")
        if command:
            out.append("  " + command)
        if after:
            say(after)

    running = not trade and j["shadow"]
    count = "three" if trade or running else "five"
    say(f"Please make one change to a scheduled job for me, over about a week, in the {count} steps below.")
    if not started.by_entry_point():
        say(IN_FOLDER)
    out.append("")
    say(f"The job: {j['id']}{names(j) if page.args.with_text else ''}")
    say(why(page, item))
    if trade:
        step(
            1,
            "Before you change anything, send me this job's last three results, and name the smaller model "
            "you propose.",
        )
        step(2, "On my yes, run the job on that smaller model, then run", note)
        step(
            3,
            "Seven days later run",
            saved,
            "and send me the page and the three latest results beside the three from before. The page counts "
            "cost, not whether the work stayed as good: that is mine to judge.",
        )
        when = "Schedule step 3 yourself, so I do not have to remember it."
    else:
        tighten = item["kind"] == "tighten_pre_check" and not running
        check = "the tighter pre-check" if tighten else "the pre-check"
        out.append("")
        say(ENDS)
        out.append("")
        say(LOOK_FIRST)
        if running:
            out.append("")
            say(IN_SHADOW)
        else:
            out.append("")
            say(OWN_RULE_TIGHTER if tighten else OWN_RULE)
            if tighten:
                step(
                    1,
                    "This job already has a pre-check that lets these runs through: show me what it tests, "
                    f"and propose a tighter one, in a file of its own saved in {scripts}: Hermes runs a "
                    "job's script from there and nowhere else.",
                )
            else:
                step(
                    1,
                    "Write a pre-check for this job: a script that decides without a model whether there is "
                    f"anything for the job to look at. Save it in {scripts}: Hermes runs a job's script "
                    f"from there and nowhere else. Its last printed line is {SLEEP} to skip a run and {WAKE} "
                    "otherwise. If only you (the model) can tell whether there is something to say, stop "
                    "here, tell me so, and suggest how often the job should run instead.",
                )
            step(
                2,
                "Do not switch it on. Put it in shadow: run this, with the path of "
                f"{'the tighter one' if tighten else 'your script'} in place of YOUR_CHECK.py,",
                started.command("shadow", f"wrap --job {j['id']} --check YOUR_CHECK.py"),
                f"Copy the wrapper file it prints into {scripts} and set the job's script to that file's "
                "name. In shadow every run still happens. After the next run, check that the shadow log it "
                "named holds a line; if not, set the job back as it was and tell me."
                + (
                    " If the old pre-check is the job's script, this takes its place, so the runs it skips "
                    "now happen too until step 4; if I say no, put the old one back."
                    if tighten
                    else ""
                ),
            )
        first = 1 if running else 3
        printed = (
            "the report command of that shadow run" if running else "the report command that wrap printed"
        )
        step(
            first,
            f"When {printed} says it has seen enough ({shadow.MIN_TICKS} runs, "
            f"{shadow.MIN_SAID} of them runs that said something), send me what it prints, as printed, and "
            f"ask me whether to switch {check} on. Check it once a day until then.",
        )
        step(
            first + 1,
            f"Only after my yes: set the job's script to {check}'s own file name in place of the wrapper's, "
            "then run",
            note,
        )
        step(first + 2, "Seven days after that, run", saved, "and send me the page as printed.")
        when = f"Schedule steps {first} and {first + 2} yourself, so I do not have to remember them."
    out.append("")
    say(
        f"{when} Change nothing else about the job, and tell me if any step fails instead of working around "
        "it."
    )
    return "\n".join(out) + "\n"


def names(j: dict[str, Any]) -> str:
    """With --with-text: the job's name and its profile's, each on one line whatever it holds."""
    name = f' "{" ".join(j["name"].split())}"' if j["name"] else ""
    return f"{name} (profile {' '.join(j['profile']['name'].split())})"


def why(page: Any, item: dict[str, Any]) -> str:
    """The page's own counts for the cut, and its sentence on the dates the job's instructions name."""
    w = page.w
    dates = where.dates_said(page.found, item["job"], trade=item["kind"] == "smaller_model")
    dates = f" {dates}" if dates else ""
    counted = f"on my token page of {w['start']} to {w['end']}"
    if item["kind"] == "smaller_model":
        on = f" on {item['model']}" if item["model"] else ""
        part = item["share_of_cost"]
        cost = "" if part is None else f", about {share(part, 1)} of this home's cost a day"
        return f"Why: {counted}, it is the largest routine job: it {item['takes']}{on}{cost}.{dates}"
    r, longer = item["replay"], item["replay_long"]
    rate = item["rate"] if where.daily(item["job"], w) else None
    said = quiet.saved_said(r, longer, "this job", rate, where.short)
    return (
        f"Why: {counted}, a pre-check {where.lower(said)}That is the most it could have saved. "
        f"{quiet.tools_said(r)}{dates}"
    )
