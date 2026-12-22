# Satis: see where your agent's tokens went, before you cut anything

One command reads your agent's own files and prints one page: how many tokens a day went to what you typed, to scheduled jobs and to work the agent started by itself, any agent its plan refuses now, and what could be cut, if anything. No model call, nothing sent, nothing written into the agent, no plugin. Python 3.11 or later, standard library only.

**1. Look at a made-up page first** (needs `uv`; nothing of yours is read):

```sh
uvx --from git+https://github.com/satis-research/satis-lesson-check satis-where --sample
```

**2. Then your own:**

| Your agent | Command |
|---|---|
| Hermes Agent | `uvx --from git+https://github.com/satis-research/satis-lesson-check satis-where --home ~/.hermes` |
| Claude Code | `uvx --from git+https://github.com/satis-research/satis-lesson-check satis-where --reader claude-code --projects '~/.claude/projects/*'` |

Without `uv`: `git clone https://github.com/satis-research/satis-lesson-check`, `cd satis-lesson-check`, then `python3.12 -m satis_counter.where --home ~/.hermes`, or the other options above (where a line says `python3.12`, type yours, such as `python3.11`).

**3. Before you believe it, three things:**

- **What it reads.** The agent's own database, logs and session files on this machine: counts, sizes, times and ids. Job and profile names are printed only with `--with-text`. There is no Satis server: run it with the network off and it prints the same page.
- **It can be wrong.** The first three cuts this page offered on our own agent were all wrong: one job was about to end, one was useful (it had something to say in half of its latest runs), and one worked in silence, so that a replay of the proposed cut skipped none of its runs. The rules were rebuilt around a replay of your own record, and on our own two agents the page now offers no such cut at all.
- **Nobody has measured a saving with it yet.** Not us, not a tester. [`proof.md`](proof.md) says what we counted on our own agent and why it proves little.

What every line means, a sample page and every option: [Where the tokens went](counter.md#where-the-tokens-went) and [in Claude Code](counter.md#where-the-tokens-went-in-claude-code-early). To tell us what your Hermes home looks like, add `--share`: it prints a short block of numbers with no name, path or text.

Also here: what the agent itself cost, by day and class ([`satis_counter.cost`](counter.md#what-the-agent-itself-cost); no key, no model); the nightly review of your corrections (it needs the `claude` command, signed in, or `--ask-command`); and the lesson check, a plugin that reminds an agent of a correction before it repeats a mistake ([`check.md`](check.md); it needs your agent's own model).

## A week in three commands (Hermes Agent)

1. The page above. Each cut it names carries a short job id. (On Claude Code the token page works; `saved` does not count its jobs yet.)
2. Make one cut it names, then record it as below, with the id from your page (`--what`: `gate`, `model`, `schedule`, `prompt`, `stopped` or `other`). Or let your agent do the week: the same page command with `--ask 1` prints a message to paste to it.

   ```sh
   python3.12 -m satis_counter.saved note --home ~/.hermes --dir ~/agent-counter --job 8e41d06c --what gate
   ```
   **Your page names no cut?** It names none on our own two agents either. Then your week is two pages: the page's command with
   `--dir ~/agent-counter` added, today and again in seven days. The second says under "Since the last page" what changed, by who asked.
3. Seven days later:

   ```sh
   python3.12 -m satis_counter.saved --home ~/.hermes --dir ~/agent-counter
   ```

The last page sets the page's forecast beside what was measured before and after the cut (in tokens weighted by list price, as the token page ranks its cuts; per day, or per run for a job that does not run every day),
and counts the days after that were below every day before; it counts full days only: from the day after the cut to the day before the agent's last run,
so after seven days it shows five or six. It subtracts what the add-on itself used, and names any part of that it cannot know. It is a before/after count on one agent, not an experiment (on our own agent a fall that came first would have swamped it: [`proof.md`](proof.md)), and it does not say the work stayed as good. If your agent's log keeps less than a week, run command 3 once midweek too; it keeps the days it has read (days it missed are named on the page and left out). What we ask back: [Feedback](#feedback).

**Second, the lessons, for people who corrected their agent on the same thing twice.** It proposes
each correction as a one-sentence lesson in a file on your machine, puts the ones you keep in front
of the agent again, and prints a weekly page: how often you corrected it, and how often a mistake came
back. Its top, from [`sample-receipt.txt`](sample-receipt.txt) (`python3.12 -m satis_counter.sample`; **the numbers are made up**):

```
Weekly receipt: sample-agent, 2027-01-11 to 2027-01-17 (7 days)
Corrections
  stretches of work in these days: 7; reviewed so far: 7
  times the person corrected the agent: 6 (0.9 a stretch)   (the 7 days before: 11 in 7 stretches, 1.6 a stretch)
  of them, a mistake already corrected before: 1 of 6 (17%)   (before: 5 of 11 (45%))
  new lessons written from these days: 5; lessons the nightly review holds in all, since the start: 18
```

Status: **an early release for testers.** Everything is off until you turn it on, and starts
watch-only: it logs and counts, it stops nothing. It does not say the lessons helped. The shortest
ways in:

- **Hermes Agent, your own counts:** [Try it in five minutes](#try-it-in-five-minutes-watch-only)
  just below (the first night: a few minutes, at most 16 model calls, on your own Claude sign-in).
- **Hermes Agent, the check before a tool call:** one folder and three `hermes` commands, in `observe`
  mode, which only logs: [The check before a tool call](#the-check-before-a-tool-call-hermes-agent).
- **Claude Code, your lessons at the start of each session:** three commands, from the project
  ([`claude-code.md`](claude-code.md): what each writes where, and how to take it out):

  ```sh
  claude plugin marketplace add --scope local satis-research/satis-lesson-check
  claude plugin install satis-lessons@satis --scope local
  echo '{"lessons_file": "/your/folder/lessons.jsonl"}' | claude plugin configure satis-lessons@satis --values-stdin
  ```

  The lesson file is one you write ([`lesson-format.md`](lesson-format.md)) or one the counter writes from
  Claude Code's sessions: [Counting a second agent](counter.md#counting-a-second-agent-claude-code-early).

**What it never sends.** Nothing goes to us: no Satis server, no telemetry, no account. Its model calls go through your own model access ([What it sends where](#what-it-sends-where)); the token page, `saved` and the Claude Code hooks make none. To take all of it out: [Removing it](#removing-it).
**Nothing a model wrote reaches your agent without your yes.** A chat can hold text you never meant as a correction, so every lesson the nightly review finds is only *proposed*; you keep or drop each (`python3.12 -m satis_lessons review FILE`; `--undo` takes the last batch back: [`SECURITY.md`](SECURITY.md)).

## Try it in five minutes (watch-only)

The smallest way in is the counter alone. It changes nothing on your agent and needs no plugin: it
reads your agent's stored chats once a night, counts where you corrected the agent, and counts how
often you had to say the same thing again.

You need: Hermes Agent with some chats in `~/.hermes/state.db`, macOS or Linux, Python 3.12 or later
(the token page above also runs on 3.11), and the `claude` command (Claude Code), signed in. If your
command is `python3.13` or a plain `python3` that is new enough, use that name. The counter's model
calls run through the `claude` command (at most 16 on the first night and 6 on each later one; the
caps are in the code). To keep the review on your own machine instead, give it a model command of your
own: [`counter.md`](counter.md#asking-a-model-of-your-own-early) (early: not measured with others).

```sh
# 1. Get this folder (clone or download this repository), then, inside it:
python3.12 -m satis_counter.sample

# 2. The first night, by hand: it reads your 10 latest chats with a person in them
python3.12 -m satis_counter --dir ~/agent-counter --lessons-file ~/agent-lessons/lessons.jsonl

# 3. The page, whenever you like (no model call, nothing written)
python3.12 -m satis_counter.receipt --dir ~/agent-counter
```

Command 1 prints the sample page from made-up data: no model, nothing read, nothing kept. Command 2
takes a few minutes (with 2 short chats, under a minute). It ends by printing what the night found,
in counts, and then what it proposes, one line a lesson, on your screen only (made-up ones here):

```
From your chats the counter proposes 2 lessons (a model's reading; no agent is given one until you keep it):
  you told your agent 3 times: Ask before deleting any file outside the project folder.
  you told your agent 1 time: Run the tests before saying a change works.
Keep or drop each: PYTHONPATH=/where/this/folder/is /full/path/to/python3.12 -m satis_lessons review ~/agent-lessons/lessons.jsonl --dir ~/agent-counter
```

That last line is a command you can paste as printed, from any folder (it names your Python and this
folder in full). It shows each proposed lesson with your own message it was read from, and asks keep or
drop. With six or more waiting it shows them in piles (said more than once; said once; said once long
ago) and one answer decides a pile, such as `k` or `k except 3 7`; a lesson that holds a command, an
address or a path is always asked about by itself. **A proposed lesson is given to no agent and checked on no call until you keep it.** If the
lessons are not what you told your agent, that is the first thing we would like to hear.

To let it run every night, add the cron line from
[The nightly counter](counter.md#the-nightly-counter) (cron needs full paths). After a week, command
3 prints your page. It holds counts and dates only, so you can share it as it is; that page is all we
ask a tester for. `~/agent-counter` itself holds text from your chats: keep it to yourself.

## The check before a tool call (Hermes Agent)

The second step, when you want it. Before a tool call runs, the plugin puts the lessons you kept
beside the planned step and asks a model which step it would take. In `observe` mode it only logs
what it would have done.

1. Copy the folder `satis_lesson_check/` into your profile's plugins folder:
   `<hermes home>/plugins/satis_lesson_check/` (the default home is `~/.hermes`; a named profile's is
   `~/.hermes/profiles/<name>/`). It needs Hermes Agent 0.21.6 or later. Tested on Hermes 0.23.6. On 1.0.8
   (2026-12-20) the install and settings steps were checked; a check verdict was not (it needs a model).
   What it was tried on, and more on installing it: [What it needs](check.md#what-it-needs).
2. See what it would do, before any model is asked. It needs Python 3.10 or later, the
   one Hermes runs on; stock macOS `python3` is 3.9, where it stops with one line saying so:

   ```sh
   python3.12 <hermes home>/plugins/satis_lesson_check/dry_run.py --lessons-file /path/to/lessons.jsonl --tool terminal
   ```

   It prints counts only: how many lessons the check would carry, which tools would be checked, and
   the size of one check's question. It does not read your `config.yaml`: pass a `gate` or
   `max_checks_per_day` you set there with `--gate` and `--checks-per-day`. **The check carries at
   most 12 lessons, lessons about tool calls first** (`kind: step`, or a `tool` named and no `kind`); a file whose
   kept lessons are all about replies gives it nothing to do under the default gate, and the dry
   run says so. **A lesson file the counter wrote, or one written before review existed, holds only
   proposed lessons until you review them** (`review`; command 2 above prints the line): with 0 kept
   lessons the check reads nothing and does nothing.
3. Turn it on, in observe mode, for that profile (`hermes plugins config satis_lesson_check` lists
   the settings):

   ```sh
   hermes plugins enable satis_lesson_check
   hermes config set plugins.entries.satis_lesson_check.settings.mode observe
   hermes config set plugins.entries.satis_lesson_check.settings.lessons_file /path/to/lessons.jsonl
   ```

   Or edit `config.yaml` yourself: merge these keys into its existing `plugins:` section.

   ```yaml
   plugins:
     enabled:
       - satis_lesson_check
     entries:
       satis_lesson_check:
         settings:
           mode: observe
           lessons_file: /path/to/lessons.jsonl
   ```

   `lessons_file` is the file from command 2 above (only the lessons you kept are read), or one you
   write yourself, a line a lesson: `{"text": "Ask before deleting any file outside the project folder.", "tool": ["terminal"]}`. In this hand-written form
   a line without `tool` makes every tool call checked, and `place` never places it. This short form is for the Hermes check only; Claude Code's hooks need the `satis-lessons/1` file ([`lesson-format.md`](lesson-format.md)).
4. Restart the agent. Settings are read once, when the plugin loads. After your next tool call,
   the last line of `<hermes home>/plugin-data/satis_lesson_check/checks.jsonl` says what happened:
   `same` or `moved_observe` is a check that worked; `gate_skip` and `no_lessons` mean no model was
   asked; `model_error` carries the error's class name ([`check.md`](check.md#when-the-log-shows-model_error)).
5. Use the agent as usual for a few days, then read the page (command 3 with
   `--check-log <hermes home>/plugin-data/satis_lesson_check/checks.jsonl`). Switch `mode` to `block`
   only if what it would have stopped looks right to you.

To stop it: `mode: "off"` (keep the quotes, the safe spelling), or remove it from `plugins.enabled`. Every setting, what a check costs
(about $0.30 to $0.60 per 100 agent steps on our agent, at list prices read on 2026-12-12; unless
you set the auxiliary slot it is asked of your agent's own main model:
[a cheaper model for the check](check.md#a-cheaper-model-for-the-check) has the lines to paste;
at most 3 checks a turn and 40 a day) and what
happens when it fails (the call runs): [`check.md`](check.md). **Lessons about replies** reach a
Hermes agent another way: `place: "on"` gives each new session the lessons you kept ([`place.md`](place.md)).

## What it is based on, and what it cannot do

On stored sessions of our own agent, we found 16 moments where the agent, shown the history as it was,
took a step the person had already corrected it on. With the lessons beside it and the last 4,000
characters of the session (this add-on's default), the check turned the step in 10 of the 16 with Claude
Opus 5.5 and in 8 with Claude Sonnet 5.5. On 9 ordinary steps, where no lesson applied, it turned none.
That is one agent, one person, and small numbers, measured offline on recorded sessions. It is not a
study of other people's agents, and it is why we are looking for testers.

What to know before you expect something of it:

- **The check notices only a change of tool.** It compares which tool the agent planned with which
  tool a second look would use (or none: answer or ask first). It does not compare arguments, so
  "use `git mv`, not `mv`" can never be flagged: both are the same terminal tool. Lessons of the
  kind "ask before you ..." or "use this tool, not that one" are what it can catch.
- **It looks at tool calls, not at replies.** On our own record most corrections were about a reply
  (46 of 56). The counter counts both kinds; the Claude Code block at a session's start carries both.
- **It is a model's opinion**, and so is the nightly review: it can miss, it can flag a step that was
  fine, and after 3 checks in one turn the rest of the turn runs unchecked.
- **The page counts; it does not prove.** "Given" and "came back" are what it can say. It has no
  comparison with the same work done without the lessons.
- **Claude Code is the newest side**: the hooks and the plugin install were each tried once, by us.

## What it sends where

There is no Satis server. Three things call a model, each through access that is already yours:

- **The nightly counter:** one `claude -p` call for each stretch of a chat, with no tools. The call
  holds that stretch in short form and the lessons found so far. **It goes wherever your `claude`
  command is set up to send it**: Anthropic on a default sign-in, or the provider or gateway you
  configured (Bedrock, Vertex, a company proxy, a local endpoint). The counter adds no address of its
  own. With `--ask-command` it runs the command you give instead, a model on your own machine for
  one, and `claude` is never run ([`counter.md`](counter.md#asking-a-model-of-your-own-early)).
- **The Hermes check:** one model call for each checked tool call, through Hermes's own model access,
  to the model your profile uses. It holds the last 4,000 characters of the session, your kept
  lessons and the planned step. With `place: "on"`, your kept lessons are also part of each session.
- **The Claude Code hooks:** no model call and no network, unless you set an ask command yourself
  ([`claude-code.md`](claude-code.md)). The block they place becomes part of the session, so it goes
  to Claude Code's model like everything else in it.

What is written: the counter's folder (text from your chats; readable by you only), your lesson file
(your words; mode 600; refused inside a git repository), and logs of counts and codes. The details:
[`counter.md`](counter.md#the-nightly-counter), [`check.md`](check.md#what-it-sends-where).

## What it needs

- **macOS or Linux.** Windows is not supported (the Claude Code hooks use a POSIX file lock, and nothing here was tried on Windows).
- **Python 3.12 or later** for the counter, the receipt and the Claude Code hooks; **3.11 or later** for the token page, `cost` and `saved`; standard library only, nothing to install.
  (On macOS, `/usr/bin/python3` is 3.9: the commands say so in one line and do nothing.) The Hermes plugin runs on the harness's own Python (3.10 or later).
- **The `claude` command, signed in,** for the nightly review only (or a command of your own given with `--ask-command`).
- **Hermes Agent 0.21.6 or later** for the check; Claude Code for its hooks.

## Updating it

Your data and settings stay where they are. What changed in each version: [`updating.md`](updating.md).

- **This folder:** `git pull` in your clone (or download it again).
- **Hermes plugin** (a copy; `plugin.yaml` in it says what is installed, now `version: "0.1.18"`): move the
  old folder out of `plugins/` (never beside the new one), copy the new one, restart:
  [the commands](updating.md#the-hermes-plugin).
- **Claude Code plugin:** `claude plugin marketplace update satis`, then
  `claude plugin update satis-lessons@satis --scope local`, then a new session.

## Removing it

Nothing is installed outside what you put there yourself. To take all of it out:

- delete the counter's folder (`~/agent-counter` above), your lesson file's folder (`~/agent-lessons`) and the cron line if you added one (`crontab -e`);
- Hermes: remove `satis_lesson_check` from `plugins.enabled` and its `entries` block, delete
  `<hermes home>/plugins/satis_lesson_check/` and the check's log folder
  `<hermes home>/plugin-data/satis_lesson_check/`;
- Claude Code: `claude plugin uninstall satis-lessons@satis --scope local` and what
  [`claude-code.md`](claude-code.md) lists as left behind; hooks in a project's `.claude/settings.json`: take the two
  entries out of that file and delete their `--dir` folder ([how](claude-code.md#settings-one-projects-claudesettingsjson));
- then this folder.

## Where the tests are

Not in this repository yet. This folder is built from a development tree whose tests of these files (about 160: the counter, the lesson file, both checks, the Claude Code
reader and this build) run before every release, together with a scan of every file here. What you can run yourself:
`python3.12 -m satis_counter.sample` prints the sample page with the real code on made-up data, and
must match [`sample-receipt.txt`](sample-receipt.txt); `python3.12 -m satis_lessons check FILE` checks a
lesson file. (Every `python -m ...` command on these pages is run from inside this folder, or with
`PYTHONPATH` set to it, with your Python 3.12 or later; stock macOS has no command called `python`.) A security problem: [`SECURITY.md`](SECURITY.md).

## All pages

| Page | What is on it |
|---|---|
| [`counter.md`](counter.md) | the nightly counter (options, caps, cron, failures); your lesson file; the weekly receipt; what the agent cost; counting Claude Code; several agents on one page; the about file |
| [`updating.md`](updating.md) | moving to a newer version: the steps, and what changed in each |
| [`check.md`](check.md) | the Hermes check: the lessons file, what it can notice, settings, what it sends, what all three parts cost in tokens, failure |
| [`place.md`](place.md) | kept lessons at the start of a Hermes session: what is placed, the limit, how to see it happened |
| [`satis_lesson_check/README.md`](satis_lesson_check/README.md) | the plugin's own page, as a Hermes plugin catalog shows it |
| [`claude-code.md`](claude-code.md) | the two Claude Code hooks, the plugin install, what each writes where |
| [`lesson-format.md`](lesson-format.md), [`about-format.md`](about-format.md) | the two file formats, written so another tool can read and write them |
| [`sample-receipt.txt`](sample-receipt.txt), [`proof.md`](proof.md) | the weekly page on made-up data; what the add-on cost on our own agent, and why it claims no saving yet |
| [`SECURITY.md`](SECURITY.md) | reporting a vulnerability in private; what is in scope |

## Feedback

**After the week in three commands, what we would like back**, as an issue on this repository: the
`saved` page as printed (counts and short ids, no names, no text; leave `--with-text` off), or four
numbers from it (the forecast a day, the measured median (or mean) a day, the days after, how many were below
every day before), and one sentence: did the job still do its work? If you ran only the token page:
was the total close to what your provider shows, was any line wrong or hard to understand, and what does "Since the last page" say?
If you send one thing: the output of the page's command with `--share` added (numbers only, no names) tells us more than anything else.

**After a week, what we would like back.** Run `python3.12 -m satis_counter.receipt --dir <your counter
folder>` and paste the page it prints into an issue on this repository (leave `--with-text` off). The
page holds counts, dates and the label you gave your agent; never a lesson, a message, a tool
argument, a file name or a model's name. If you would rather not paste it, five numbers are enough:
nights reviewed, corrections found, lessons the review holds, how many came back, and the review's
input tokens. And one sentence the page cannot give us: was any lesson wrong, or not something you actually said? Please do not send sessions, lessons or the log itself.
