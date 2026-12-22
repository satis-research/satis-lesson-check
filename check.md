# The check before a tool call (Hermes Agent): lessons file, settings, cost, failure

The reference page for the Hermes plugin in `satis_lesson_check/`. The short way in is the front
page, [`README.md`](README.md); the counter and the weekly page are on [`counter.md`](counter.md).

## What it needs

Installing the copied folder: Hermes Agent 0.21.6 or later (by its manifest and the harness's
source; not run there). Tested on Hermes 0.23.6. On 1.0.8 (2026-12-20) the install and settings
steps were checked; a check verdict was not (it needs a model). Verdicts so far: only on 0.23.6; from a local model on scratch homes, and on
2026-12-14 the first 3 from a hosted provider, on one real agent ([counts](check.md#what-it-needs)).
On a gateway serving several profiles, 0.1.9 and earlier failed every check ([fixed in
0.1.10](check.md#when-the-log-shows-model_error); a run on a scratch gateway with two profiles
passed, and that real agent's checks work since the update). A copied folder needs nothing more:
`hermes plugins adopt` is for a git clone and says "nothing to adopt" here. Hermes 0.23 refuses a
model with a context under 64K for its own agent loop (it matters with a small local model). The
plugin declares no capability and needs none
([`check.md`](check.md#capabilities-hermes-023-and-later)).

- Hermes Agent 0.21.6 or later (a blocking `pre_tool_call` hook and `ctx.llm`; the manifest says
  so as `requires_hermes`; that floor comes from the manifest and the harness's source and was not
  run). Tested on Hermes 0.23.6. On 1.0.8 (2026-12-20) the install and settings steps were checked;
  a check verdict was not (it needs a model). What it was tried on, all of it: on 2026-12-14, version 0.1.8 was run in a real Hermes 0.23.6 agent loop on a scratch profile (one profile in its home) with a made-up file of 40 kept lessons, 3 of them about the terminal tool. The real terminal tool ran, and the check called a local model and logged a verdict. The agent's own turns were scripted by a small local proxy, because the local models tried fail at native tool calls. On the one real agent with several profiles on one gateway and a hosted provider, the check opened and its model call failed every time (`UnscopedSecretError`, fixed in 0.1.10: [When the log shows `model_error`](#when-the-log-shows-model_error)); the fix has a unit test, and on 2026-12-14 it was run on such a gateway: a scratch Hermes 0.23.6 home with `gateway.multiplex_profiles: true`, two profiles and one real gateway serving both, made-up keys for each profile, the agent's turns scripted by the local proxy and the check's question put to a local model. There 0.1.8 failed every check with `UnscopedSecretError` on both profiles, and 0.1.10 logged a verdict on both, each call with its own profile's key. On 2026-12-14 that real agent (Hermes 0.23.6, one gateway serving several profiles, a hosted provider) was updated to 0.1.10: its check log since the update has 19 rows, 16 `gate_skip` (a step the check does not look at), 3 verdicts (all `same`) and no `model_error`. Those 3 are the only verdicts seen from a hosted provider so far.
  Hermes 0.23 refuses a model with a context under 64K for its own agent loop: the harness's
  rule, not the check's; it matters if you run a small local model.
- Python 3.10 or later (the harness's own). Standard library only; nothing to install.
- A lessons file: one JSON object a line, each with a `text` (the lesson, in a sentence) and optionally
  a `tool` (a tool name or a list of names the lesson is about). For example:

  ```json
  {"text": "Ask before deleting any file outside the project folder."}
  {"text": "Run the tests before saying a change works.", "tool": ["terminal"]}
  ```

  Give each lesson a `tool` where you can: the default gate checks only calls of the tools your lessons
  name. The last 12 lines are used. You can write this file yourself, or let the nightly counter ([`counter.md`](counter.md))
  propose lessons from your corrections into a lesson file (`--lessons-file`); of that file the check
  reads only the lessons you kept. The counter's own working file (`review/...review.lessons.jsonl`) is
  never read as lessons: a model wrote it and nobody has said yes to it.

## What the check can and cannot notice

The check asks a model which step it would take with your lessons beside it, and compares only
**which tool** that step uses with the tool the agent planned. So it notices "a different tool" and
"no tool at all: answer or ask the person first". **It does not compare arguments.** A lesson like
"use `git mv`, not `mv`" can never be flagged when both run in the same tool (a terminal): the
planned call and the better one look the same to it. Lessons that work are of the kind "ask before
you ...", "do not ... without ...", "use the search tool, not the shell, for ...". For "never run
this exact command", a rule-based hook is the better tool.

It looks before a tool call, not at what the agent says, and after `max_checks_per_turn` checks in
one turn (3 by default) the rest of that turn runs unchecked.

## Settings

| Setting | Default | What it does |
|---|---|---|
| `mode` | `off` | `"off"`: nothing runs (in YAML keep the quotes, the safe spelling). `observe`: check and log, never stop a call. `block`: stop a call the check turned, with a message the agent sees |
| `lessons_file` | none | the lessons file (the counter's, your own lesson file, or one you wrote); none means no check |
| `agent` | `hermes` | with your own lesson file: the label of this agent; lessons scoped to another agent are not used |
| `gate` | `tool` | check only calls of tools a lesson names (a lesson without `tool` always lets the check run); `all`: check every call |
| `history_chars` | 4000 | characters of the session's end the check reads (500 to 20000) |
| `task` | `satis_lesson_check` | the auxiliary slot the check's model call uses |
| `timeout_seconds` | 20 | a check slower than this, the database read included, lets the call run; a value over 25 is read as 25 (the harness's own hook limit is 30 s, and past it the harness blocks the call) |
| `max_checks_per_turn` | 3 | after this many checks in a turn, the rest of the turn runs unchecked |
| `max_checks_per_day` | 40 | after this many model calls in one local day (counted from the check's own log, back to midnight), the rest of the day runs unchecked and the log says `day_limit`; with a limit set and no log file, no call is checked (`no_log`: the count has nowhere to live); when a write to the log fails, the one check already under way has gone out and the calls after it run unchecked until a write succeeds; two processes writing one log each keep their own count between looks at the log, so together they can reach up to about twice the limit (a limit of 20 gave 39); 0 is no limit |
| `log_file` | `<hermes home>/plugin-data/satis_lesson_check/checks.jsonl` | where the log goes |
| `state_db` | `<hermes home>/state.db` | the session database, opened read-only |

`hermes plugins config satis_lesson_check` lists these (the manifest carries them as `config_schema`).
Each can also come from an environment variable `SATIS_LESSON_CHECK_<SETTING>`.

A new log is readable by you only; a log that is already there keeps the permissions it has, so for one
made by an earlier version type `chmod 600 <hermes home>/plugin-data/satis_lesson_check/checks.jsonl` once.

### A cheaper model for the check

Unless you say otherwise, the check is asked of your agent's own main model. To give it its own
model, add an `auxiliary:` block at the top level of the profile's `config.yaml`, beside the
`plugins:` block (both shown whole here; `satis_lesson_check` is the slot's name, the `task`
setting above):

```yaml
plugins:
  enabled:
    - satis_lesson_check
  entries:
    satis_lesson_check:
      settings:
        mode: observe
        lessons_file: /path/to/lessons.jsonl

auxiliary:
  satis_lesson_check:
    provider: <provider id>   # EXAMPLE placeholder: a provider your profile can already reach
    model: <model id>         # EXAMPLE placeholder: a cheaper model that provider serves
```

Replace both placeholders with your own names (the ones your profile already uses for that
provider), then restart the agent. Which model to choose is yours: the numbers on this page were
measured with Claude Opus 5.5 and Claude Sonnet 5.5 only.

The other way is `SATIS_LESSON_CHECK_MODEL`, which also needs your consent to a model override: set
`plugins.entries.satis_lesson_check.llm.allow_model_override: true` in `config.yaml`. The plugin
does not declare the `llm.model_override` capability, so the harness shows no consent prompt for it.
Without the consent every check is a `model_error` and the call runs.

## Capabilities (Hermes 0.23 and later)

Hermes 0.23 gates some plugin abilities behind capabilities you grant. **This plugin declares none
and needs none for the check.** It asks through a task slot it registers itself
(`auxiliary.satis_lesson_check`), and the harness lets a plugin use its own slot without
`llm.task_override`; that capability is for the built-in slots, which the plugin never names (read
in the harness source on 2026-12-14). A line at load that lists `llm.task_override` among
capabilities not granted does not stop the check: on 0.23.6 the check reached the model with
nothing granted (2026-12-14).

If your harness refuses the slot all the same, the check asks once more without it, so the question
goes to your agent's active model, and every log row of that process carries `"task_refused": true`.
If you see that, the auxiliary slot you set is not being used: tell us (an issue with the log line
is enough; it holds no text of yours).

To see it work: set `mode: observe`, restart, make one tool call a lesson is about, and read the
last line of the log. `same` or `moved_observe` means the model was asked and answered.
`model_error` comes with `"error"`, the error's class name (for example `PluginLlmTrustError` when
the harness refused a model override).

## What it sends where

- **One model call per checked tool call**, to the model your profile uses for the check (the auxiliary
  slot above, else your agent's own model), through the harness's own model access. The call holds the
  last 4,000 characters of the session (`history_chars`), your lessons, the planned step, and the
  tools seen in the session: each tool's name with the argument names and value types it was called
  with (not the values).
  Nothing else is sent, and nothing is sent anywhere else: there is no Satis server.
- **It reads** your session database, read-only, and the lessons file.
- **It writes** one log file, and nothing else: never your memory, prompt, settings or sessions. The log
  holds counts, labels and lesson ids only (time, a short hash of the session id, the tool name, the mode, a reason
  code, the number of lessons, the prompt's length, the seconds taken, and on a model error the
  error's class name). Never a lesson, an argument or a
  message. After 3 model errors in a row it also writes one warning line to Hermes's own log, with
  the error's class name only ([below](#when-the-log-shows-model_error)).

  Since 0.1.11 a row where the model was asked also holds `lesson_ids`: the ids of the lessons sent
  to it, in the order sent. A row for a placed block holds `placed_ids`: the ids of the lessons in
  that block, in order. Both are ids, never text: a lesson's `id` in a lesson file; for a line of a
  plain file, which has no id, a 12-character hash of its text. At most 50 a row; `lesson_ids_more`
  or `placed_ids_more` counts the rest.

  `"asked": true` in a row means the question was handed to the model, so a `timeout` row without it
  ran out of time before the model was asked (rows written by 0.1.16 and earlier never have the field).

## Cost

**All three parts, in tokens.** Each part spends the tokens of the model it runs on; on a plan with
a usage window instead of a price per token, that is the same window your agent's own work uses.

| Part | Runs by default? | What it adds | Its limit | Cheaper |
|---|---|---|---|---|
| The counter's nightly review ([`counter.md`](counter.md)) | only when you or your cron run it | reads the day's sessions once: at most 6 calls and 540,000 characters a night (about 300,000 input tokens) | 1,000,000 input tokens in any 7 days, fixed in the code | `--model` with a cheaper model, or `--ask-command` with a local one |
| The check (this page) | no: `mode` is `off` until you set it | 1,400 to 2,500 input tokens for each call it checks; nothing for a call the gate passes over | 3 checks a turn, 40 a day (about 100,000 input tokens a day at the very most) | a lower `max_checks_per_day`; [a cheaper model](#a-cheaper-model-for-the-check); a `tool` on every lesson |
| Lessons placed at the start ([`place.md`](place.md)) | no | up to about 950 tokens in every request of the session (about 1,900 with two sections), in the cached part where your provider caches | one section; two only with `place_sections: 2` | one section |

If tokens are what you run short of, start with the counter alone, on a cheaper or a local model,
and switch the other two on only when its weekly page shows mistakes coming back. Observe mode
costs the same as blocking: the model call is made either way.

Each checked call adds one model call with the default 4,000-character history. With the default tool
gate, the check ran on about 23.5 of every 100 steps of our agent's ordinary work. That rate assumes
every lesson names its tool, as the counter's lessons do; a lesson you write yourself without a `tool`
is checked on every call, which costs about four times as much.

With the default tool gate, at list prices read on 2026-12-12 (no caching), that came to about $0.60
per 100 agent steps with Claude Opus 5.5 as the check's model, and about $0.30 with Claude Sonnet 5.5.

**Which model pays.** Unless you set the auxiliary slot, the check is asked of your agent's own main
model, at that model's price. A cheaper model in the slot is the first thing to set if cost matters:
[a cheaper model for the check](#a-cheaper-model-for-the-check) has the lines to paste.

**Which lessons make it run.** In a lesson file, a lesson about replies (no tool named, not marked
`step`) is shown to the check but never makes it run; a lesson that names tools makes it run on those
tools; a `step` lesson with no tool, or a line with no `tool` in a plain file you wrote, makes it
run on **every** call. The check carries at most 12 lessons from a lesson file: lessons about tool
calls take the places first, the most recently said first, and lessons about replies fill the places
left (before 0.1.8 the 12 most recently said won, whatever their kind). A file whose kept lessons
are all about replies never makes it run under the default gate. `dry_run.py` (front page, step 2)
tells you which of these you have before anything is spent.

What `dry_run.py` exits with (`--help` says the same). The result is in its last line, not in the
exit code:

- **0:** the report was printed, whatever its result: a call of the tool you named would be checked
  (`CHECKED`), would run unchecked because no carried lesson names the tool (`gate_skip`), or the file
  was read and holds no kept lesson (`no_lessons`); with `--gate-report`, the report was printed.
- **1:** with one line, on a Python older than 3.10.
- **2:** the lesson file is missing, cannot be read as text or is not a `satis-lessons/1` file (with
  `--gate-report`, the labelled file too); or an option it does not take or a value it refuses (its
  usage line says which).

At most 3 checks a turn and 40 a day by default (`max_checks_per_day`; one check is roughly 1,400 to
2,500 input tokens at the default history, so the daily limit is about 100,000 input tokens at
most). The default was 200 before 0.1.11: on the first real agent the check ran far below 40 a day,
and a smaller ceiling bounds the cost of a fault. Your cost depends on your model, your prices and how many of your
calls your lessons are about.

## How well the gate picks

The gate is the free step before a check: with `gate: tool` a call is checked only when a
carried lesson names its tool (or names none). To see how well it picks on your own steps,
write one line a step, `{"tool": "terminal", "args": {}, "lesson": 7}` (`"lesson": null`
when no lesson applies), and run:

    python3.12 <hermes home>/plugins/satis_lesson_check/dry_run.py --lessons-file /path/to/lessons.jsonl --gate-report steps.jsonl

For the default gate and for `gate: all` it prints in how many labelled steps the gate let in
the lesson you named, how many lessons it let in a step (median, mean, largest), how many steps
it let nothing in, and the ids of the lessons it missed. Counts and ids only; no model call.

## When it fails

It fails open: on any error, a timeout, an unreadable answer (empty, or one that names no tool in
words where a tool's name belongs, such as `{"tool": 42}`), no database, no history or no lessons,
the call runs and the log says why (`timeout`, `model_error` with the error's class name,
`no_lessons`, `gate_skip`, `turn_limit`, `day_limit`, `no_log`, and so on). A blocked call
that the agent takes again unchanged in the same turn runs without a second check, so a block cannot
loop.

One thing to know: Hermes itself blocks a tool call when a hook raises or runs past
`plugins.hook_callback_timeout` (30 seconds unless you changed it). The check therefore catches every
error inside itself and gives up by its own clock first (`timeout_seconds`, 20 by default, never more
than 25). If you have set the harness's limit below 27, set `timeout_seconds` at least 2 seconds under
it, or a slow model answer would block the call instead of letting it run.


## When the log shows `model_error`

A row with `"code": "model_error"` means the check's own model call failed: nothing was checked. In
`observe` mode the tool call went ahead as it would have anyway; in `block` mode it ran too. The
row's `"error"` is the error's class name (never its message): that name is the thing to report.
After 3 `model_error` rows in a row, the plugin also writes one warning line to Hermes's own log
saying the check has not worked 3 times in a row, with that name; it says so again only after a
check has worked in between.

**Versions 0.1.9 and earlier fail on every check with `UnscopedSecretError` on a gateway that serves
several profiles** (`gateway.multiplex_profiles: true`): the check's model call ran where Hermes
could not tell which profile's credentials to use. A home with one profile did not show it. Update
to 0.1.10 ([`updating.md`](updating.md#the-hermes-plugin)). The fix has a unit test, and a run on
such a gateway passed (a scratch home, two profiles, a local model), and after the update the one real agent of that kind, on a hosted provider, logged verdicts and no `model_error` ([what it was tried on](#what-it-needs)). If the rows still say `UnscopedSecretError` after the update, please
tell us (an issue with the log row is enough; it holds no text of yours).
