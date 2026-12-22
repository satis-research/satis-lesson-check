# Satis lessons for Claude Code

Status: **early, for testers; keep it on watch-only.** Tested on made-up hook input, and tried
once in a real Claude Code session (one headless session and one resume, a scratch folder with
its own settings, three made-up lessons, watch-only, no ask command): the two kept lessons
arrived and the retired one did not, the log said `gate_match` for `Bash` and `gate_skip` for
`Read`, no hook error, 0.03 to 0.04 s a hook. Not tried anywhere real: `--ask-command`,
`--mode block`, a long session, a helper agent.

Two commands that read your lesson file (`satis-lessons/1`, the same file the Hermes check and
the counter use) and nothing else of yours:

- **`session-start`** prints your kept lessons for the agent label `claude-code` as one plain
  block; the agent places it at the start of the conversation. Whole lessons only, the most
  recently said first, always under the agent's 10,000-character cap (the last line says how
  many older lessons had no room). Nothing is printed when you have no lesson for this agent.
  When lessons wait for your yes (3 or more, or one proposed over 14 days ago) it ends with one
  sentence asking the agent to run `review FILE --sheet` and ask you once, at most once in 7 days
  (the mark `nudged` in `starts.jsonl`; without `--dir` there is no record, so it comes each time).
- **`pre-tool`** gives a planned tool call a second look against the lessons. Watch-only by
  default: it prints nothing and the call goes on; one line goes to its log. With
  `--mode block` a call the second look would replace is stopped once, with the lessons by
  number as the reason the model sees (nothing from the check's answer); the same step taken
  again unchanged runs unchecked, any other step is checked as usual.

## What it does not do (read before turning anything on)

- **The second look here sees no history.** The agent writes its session file late, so the
  hook does not read it: the model is shown the planned call and the lessons only. The check
  that was measured on stored sessions saw the end of the history as well. This one is
  unmeasured; every log line carries `"history": false`. Keep it on watch-only until its log
  has been read against what you actually corrected.
- **It asks a model only if you give it a command to ask with** (`--ask-command`): a program
  of yours that reads the prompt on standard input and prints the answer. It is run without a
  shell, inside `--timeout` seconds (default 20), at most `--max-checks-per-turn` times per
  prompt of yours (default 3). The prompt holds your lessons and the planned call's
  arguments: send it only where you would send the session itself. Without `--ask-command`
  (or without `--dir`) nothing is asked; the log only notes that a lesson names the tool.
  Do not use the agent's own headless mode as the ask command until that has been tried: its
  runs may be stored beside your sessions and may start these hooks again.
- **Lessons about replies are placed, never checked.** Most corrections are about a reply,
  not a tool call; `session-start` carries those, `pre-tool` is opened only by a `step`
  lesson (one naming this tool, or none).
- **Every fault lets the call go on**: a missing or damaged lesson file, input that is not
  JSON, an ask command that fails, is slow or prints nothing, a mistyped option, a Python
  older than 3.12. No lesson is placed in any of these cases. A lesson file that cannot be read
  as `satis-lessons/1` at a session's start (a missing file, one without its first line, or the
  counter's own working file `review/...review.lessons.jsonl`, which is never a lesson file) is
  said in the session itself: one line, "no lessons placed", shown to you and not to the agent.
  `python3.12 -m satis_lessons check FILE` says what is wrong with the file. A Python that is too
  old writes one line to standard error, which the agent shows only in its debug view.

## Install as a plugin (the short way; watch-only)

**Status: installed once, on 2026-12-13, in a scratch project with Claude Code 2.1.332 and made-up
files: the block arrived, both logs were written, removal worked as described below. One person,
one machine, one version.** If a step does not do what this says, the settings in the next
section are the way that has been tried longer.

This folder is also a Claude Code plugin (`satis-lessons`) and its own marketplace (`satis`), so
the two hooks can be installed without editing a settings file. From the project you want them
in:

```sh
claude plugin marketplace add --scope local satis-research/satis-lesson-check
claude plugin install satis-lessons@satis --scope local
echo '{"lessons_file": "/your/folder/lessons.jsonl"}' | claude plugin configure satis-lessons@satis --values-stdin
```

**The third command is needed: the install asks for nothing.** It only prints that the options are
not set ("userConfig options not yet set (1 required)" is expected: the third command sets it), and
until the lesson file is set the plugin does nothing. (The install's own message
names two other ways: `/plugin configure satis-lessons@satis` inside Claude Code, or
`--config lessons_file=/your/folder/lessons.jsonl` on the install line. The third command above
is the one that was tried.) The three values, all full paths:

- **`lessons_file`**: your `lessons.jsonl`. Needed. Read-only.
- **`about_file`**: your `about.jsonl`, or leave it out. See "The about file" below before you
  set it.
- **`python`**: leave it out when `python3.12`, `python3.13` or `python3.14` is on the `PATH`
  Claude Code was started with (the hook finds it when `python3` itself is older); otherwise
  the full path of a Python 3.12 or later.

**What is written where. `--scope local` does not keep everything in the project:**

- The project's `.claude/settings.local.json` (made if it is not there) gets the marketplace and
  the plugin being on. Without `--scope local`, on either line, that goes to your user settings
  and holds for every project on the machine: the same warning as for the user settings below.
- **The three values go to your user settings** (`~/.claude/settings.json`, key `pluginConfigs`),
  whatever the scope. So the paths of your files are in a file outside the project, and a
  session started without the user settings (`--setting-sources project,local`) gets no block.
- Claude Code keeps a copy of this folder under `~/.claude/plugins/cache/` and two entries in
  its own lists under `~/.claude/plugins/`.
- The logs (`starts.jsonl`, `checks.jsonl`) go to `~/.claude/plugins/data/satis-lessons-satis/`;
  that path is what `--starts-log` and `--check-log` take.

Read the folder before you install it, as with any plugin: Claude Code runs a plugin's hooks
without asking again.

What the plugin does is exactly the two commands above, watch-only: `session-start` with your
files, `pre-tool` with no ask command, so no model is asked and nothing is ever stopped. It has
no option for `--mode block` or `--ask-command`; for those use the settings below instead of the
plugin, not both (with both, the block would be placed twice).

**To take it out:** `claude plugin uninstall satis-lessons@satis --scope local`, then
`claude plugin marketplace remove satis`. Claude Code deletes the data folder with the plugin
(the logs; never your lesson file) and takes the three values out of your user settings. What
stays: an empty `"pluginConfigs": {}` in the user settings; the project's
`.claude/settings.local.json` with two empty entries (delete the file if it was made for
this); the cached copy of the folder, which Claude Code clears later by itself.

**If no block arrives:** a lesson file that cannot be read is said in the session ("no lessons
placed"); a file with no kept lesson places nothing and says nothing (`python3.12 -m satis_lessons
review FILE --list` shows what waits for your yes). Was the third command run (`claude plugin
list` shows the plugin; the hook says "no lesson file is set" only in the debug view)? Then
`/plugin`, the "Errors" tab;
then the hook by hand:
`echo '{}' | CLAUDE_PLUGIN_OPTION_LESSONS_FILE=/your/folder/lessons.jsonl python3 /path/to/this/folder/hooks/satis_hook.py session-start`
prints the block, or one line that says why not.

## Settings (one project's `.claude/settings.json`)

Put the hooks into **the `.claude/settings.json` of one project you choose**, not into your user
settings: there they would run in every project on the machine. If that file already has a
`hooks` key, **merge**: add the two entries below to the lists already under `SessionStart` and
`PreToolUse` (or add those two keys beside the ones there). Do not paste over the file, or the
hooks you had are gone. If the project has no such file, this is the whole file:

```json
{
  "hooks": {
    "SessionStart": [
      {
        "matcher": "startup|clear|compact",
        "hooks": [
          {
            "type": "command",
            "command": "PYTHONPATH=/path/to/satis-lesson-check /path/to/python3.12 -m satis_claude_code session-start --lessons-file /your/folder/lessons.jsonl --dir /your/folder/claude-code-check",
            "timeout": 10
          }
        ]
      }
    ],
    "PreToolUse": [
      {
        "hooks": [
          {
            "type": "command",
            "command": "PYTHONPATH=/path/to/satis-lesson-check /path/to/python3.12 -m satis_claude_code pre-tool --lessons-file /your/folder/lessons.jsonl --dir /your/folder/claude-code-check",
            "timeout": 30
          }
        ]
      }
    ]
  }
}
```

`--dir` is a folder of yours for `starts.jsonl` (from `session-start`; see below) and
`checks.jsonl` (time, a code, the tool's name, counts, a
hash of the session id: never a lesson, an argument or a message) and `state.json` (hashes and
counts). Leave `onFailure` unset: the agent's default lets a call go on when a hook fails,
and this hook is built on the same rule.

Since 0.1.11 a row where the model was asked also holds `lesson_ids`: the ids of the lessons sent
to it, in the order sent. A row for a placed block holds `placed_ids`: the ids of the lessons in
that block, in order. Both are ids, never text: a lesson's `id` in a lesson file; for a line of a
plain file, which has no id, a 12-character hash of its text. At most 50 a row; `lesson_ids_more`
or `placed_ids_more` counts the rest.

**To take the hooks out:** delete the two entries from that `settings.json` (or the file, if you
made it for this). They stop with the next session; nothing else was installed. The `--dir`
folder holds only the logs named above and can then go to the Trash. Your lesson file is yours
and is not touched.

**If no block arrives:** a hook started with a Python older than 3.12 does nothing and shows no
error in the session (it writes one line to standard error, which the agent shows only in its
debug view). Run the hook's command by hand, with the same Python, in a terminal:
`echo '{}' | PYTHONPATH=... /path/to/python3.12 -m satis_claude_code session-start --lessons-file ...`
prints the block, or the line that says why not.

## The about file (what you wrote about yourself)

`session-start --about-file /your/folder/about.jsonl` also places what you wrote about
yourself (`satis-about/1`, the page `about-format.md`; you add entries with
`python3.12 -m satis_lessons.about add`): after the lessons, in the room they leave
under the agent's 10,000 characters, whole entries only. The lessons keep their room; when none
is left the about block is left out whole. A fault in either file does not cost the session the
other. With `--dir`, the line in `starts.jsonl` gains `about` (entries placed) and `about_left`
(entries left out), and `python3.12 -m satis_lessons.about summary FILE --starts .../starts.jsonl`
says at how many session starts the agent was given entries, in the 7 days ending today. That is
"given", not "used". **If Claude Code is the only agent you use, this command is your page:** the
weekly receipt needs a counter folder with a finished night and prints nothing about the file
without one. With one, the receipt prints the same line (`--about-file` and `--starts-log`), but
over its own days, which end yesterday (except on the day the counter first ran): a session you
started today shows there tomorrow, or today with `--until` set to tomorrow's date. The file goes into the
agent's instructions and so to the model provider: read `about-format.md` on what must never be in
it. Tried once in a real scratch session (two made-up entries; the agent quoted both).

## One page for several agents

`session-start` takes `--dir` too (the same folder): it then adds one line a session to
`starts.jsonl` there (the time, how many lessons were placed, their ids, how many of them were learned on
another agent; never a lesson). With a counter folder for each agent,

```
python3.12 -m satis_counter.agents --agent hermes=~/agent-counter --agent claude-code=~/cc-counter \
    --check-log claude-code=/your/folder/claude-code-check/checks.jsonl --lessons-file /your/folder/lessons.jsonl
```

prints one line an agent with how it was counted, a total only of lines counted the same way,
and what your lesson file says each agent is given. It prints no number for a lesson learned on
one agent and said again on another: each counter knows only its own agent's lessons, so that
repeat is written down as a new lesson. Made-up data only so far.

## What Claude Code cost (for the page's cost line)

```
python3.12 -m satis_counter.cost --dir ~/cc-counter --reader claude-code --projects /full/path/to/a/project/folder
```

writes `cost/runs.jsonl` into that counter folder from the usage each answer recorded in the
session files of the folders you name (the same folders as the counter; none by default): token
counts, the model's name and the day, never text or a session's id. With it the page above has
a cost for Claude Code, and a total across agents. Two things to know:

- Helper agents (sub-agents a session started) keep their own files beside the session. They
  are not opened, so the cost is too low by their calls, and the page says by how many files.
  `--helper-usage` opens them for the token counts only.
- A session started by a script (`claude -p` or the SDK) from a plain terminal is marked in its
  file (`entrypoint: sdk-cli`). The nightly counter leaves such sessions out, because their first
  message is a brief and not a person's words, and says how many it left out
  (`--include-scripted` reads them too). The cost keeps them, under the class "scripted"
  beside "session". The files hold no result for a run, so there is no "ended with nothing"
  line. Seen on one real folder (counts only): `sdk-cli` and `claude-desktop` were the values
  there; other `sdk-` values are an assumption. **"Not scripted" means "not started through
  the SDK", nothing more:** a session another program opened in the desktop app
  (`claude-desktop`) counts as a person's. That includes `claude -p` run by anything under the
  desktop app: the app sets the mark for every process it starts (seen on one machine), so
  scripted sessions are under-counted there.

Read on one real folder so far (counts only: no unreadable line). Where helper agents' files are is from Claude Code's documentation
(`<project folder>/<session id>/subagents/agent-<id>.jsonl`, read 2026-12-13); whether an
answer's usage is repeated on each of its lines as assumed is to be settled on a real folder.
Claude Code removes old session files (after 30 days unless set otherwise): run the command at
least that often; lines of sessions whose files are gone are kept.

## The log's codes

`no_lessons`, `gate_skip` (no kept step lesson names this tool), `gate_match` (one does; no
model was asked), `same` (asked; the same kind of step), `moved_observe` (asked; another step;
watch-only), `moved_block` (stopped once), `retry_pass` (the stopped step taken again),
`turn_limit`, `timeout`, `model_error`, `unreadable` (the model's answer could not be read),
`no_tool` (the hook's input names no tool; input that is not JSON is logged so), `internal_error`.

## Open, to settle on a real session

1. Settled by the one real try: a resumed conversation still holds the block placed at its
   start (the agent stores it in the session's file), so the matcher above rightly leaves
   `resume` out. One session, one resume.
2. Whether the block is placed for the agent's helper agents (the pre-tool line says
   `"helper": true` when the call comes from one).
3. What the second look says without history: the share of `moved_observe` among asks, read
   against the counter's corrections for the same days.
