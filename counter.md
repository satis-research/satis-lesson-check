# The nightly counter, your lesson file and the weekly receipt

The reference page for the counting half of the add-on. The short way in is the front page,
[`README.md`](README.md); the check before a tool call is on [`check.md`](check.md).

Contents: [The nightly counter](#the-nightly-counter) ·
[Your lessons as a file you own](#your-lessons-as-a-file-you-own) ·
[The weekly receipt](#the-weekly-receipt) ·
[What the agent itself cost](#what-the-agent-itself-cost) ·
[Counting a second agent: Claude Code](#counting-a-second-agent-claude-code-early) ·
[One page for several agents](#one-page-for-several-agents) ·
[What you wrote about yourself](#what-you-wrote-about-yourself-early)

## The nightly counter

The second half of the add-on, in `satis_counter/`: once a night, it reads the day's sessions of your
agent and counts. It finds the places where you corrected the agent, writes each as a one-sentence
lesson, and notes when you had to say a lesson the nightly review holds again. That last count is the
receipt: if the check works, it goes down. It is counting only: it writes nothing to your agent's
memory, prompt, settings or sessions.

It needs Python 3.12 or later (standard library only) and the `claude` command (Claude Code), signed
in. Cron runs with almost no `PATH`, so give both by their full paths: `which python3.12` and
`which claude` print them. (On macOS, `/usr/bin/python3` is 3.9: the counter then writes one line,
"not run: Python 3.9 ...", to `counts.log` and does nothing.) Run it once by hand, then schedule it:

```sh
PYTHONPATH=/full/path/to/satis-lesson-check /full/path/to/python3.12 -m satis_counter \
  --dir /full/path/to/agent-counter --claude /full/path/to/claude
```

```
# crontab -e: every night at 03:30 (one line)
30 3 * * * PYTHONPATH=/full/path/to/satis-lesson-check /full/path/to/python3.12 -m satis_counter --dir /full/path/to/agent-counter --claude /full/path/to/claude >> /full/path/to/agent-counter/nightly.log 2>&1
```

| Option | Default | What it does |
|---|---|---|
| `--dir` | (required) | the counter's own folder, readable by you only; keep it outside any git repository (it holds your sessions' text) |
| `--state-db` | `~/.hermes/state.db` | your agent's session database, opened read-only (a named profile's is under `~/.hermes/profiles/<name>/`) |
| `--model` | `claude-opus-5-5` | the model that reads the sessions |
| `--claude` | `claude` | the `claude` command; under cron, its full path |
| `--ask-command` | none | ask through a command of your own instead of `claude`, a model on your own machine for one (see "Asking a model of your own") |
| `--body-max` | 300,000 | the most characters of one working stretch that an ask holds; a longer one is read as its beginning and its end. Lower it for a model with a small context window |
| `--group` | `agent` | a name for this agent, used in file names |
| `--first-sessions` | 10 | on the first run, how many of your latest sessions it starts from; later runs take only sessions started after those, or at the same moment as the latest of them (never one the first run left out) |
| `--lessons-file` | none | also keep your lessons in a file you own and may edit (see "Your lessons as a file you own"); a full path outside any git repository |
| `--agent` | `hermes` | the label this agent has in that file (lower-case letters, digits, `.`, `_`, `-`) |

Sessions started by cron jobs, one-shot runs, delegated sub-agents and kanban tasks are left out: it
counts only sessions with a person in them.

**What it sends where.** One `claude -p` call for each stretch of a session (a "night": a new one
starts after a 4-hour pause), with no tools and no session kept. The call holds that stretch in short
form (long messages and tool results are cut) and the lessons the nightly review holds so far. The
calls run on your own Claude Code sign-in: they count against your Claude plan, or are billed to your
account, like any `claude -p` call you make; the model is Claude Opus 5.5 unless you pass `--model`. Nothing else is sent,
and nothing goes to us. **It writes** only under `--dir`, and **what it writes there holds your
sessions' text**: the imported sessions (`import/`), the model's answers (`<group>.answers.jsonl`) and
the review (`review/`: nights, corrections, lessons). Beside them: its token use (`usage.jsonl`, numbers
only) and `counts.log`, which holds counts and status lines only. Files are made readable by you only.

**Caps, fixed in the code.** 6 calls and 540,000 prompt characters a night (the first night: 16 calls
and 900,000); at most 1,000,000 input tokens in any 7 days: past that it makes no call, writes one line a night saying
from about when it goes on, and goes on by itself. A stretch
longer than 300,000 characters in short form (several hundred steps with no four-hour pause) is read as
its beginning and its end, half each; the log says how many events in the middle were not read, and a
correction there is not counted. A failed call is sent once more; then the night ends and the
stretch is asked again the next night; the log line says why the call failed (`claude` not found, an
error it reported, no answer in 30 minutes). The first night's larger caps hold until a night gets an answer,
so a first run whose calls all fail (no `claude` found, say) does not use them up.

**When it fails** it writes one line in `counts.log` and touches nothing else. Every run, by hand or
from cron, prints a short summary: the lines it wrote to `counts.log`, how many lessons it proposes and
the command to keep or drop them (the lessons' text only at a terminal), then its last line. The cron
line above sends that summary to `nightly.log` in the counter's folder, so cron mails nothing. The
night's last line also goes to `last-night.txt`. Before the
agent has had a chat with a person: "Nothing to review yet: the agent has had no chat with a person in
these days. Come back after one." (exit 0). With something to review, no `claude` command found and no `--ask-command`:
"The review needs the `claude` command (install Claude Code and sign in) or --ask-command; neither
was found." (exit 2). A night with nothing to review says so without looking for `claude`.
Any other fault of the review: "review failed: " and the error's kind, never its text (exit 2). A
database without a table or column the counter reads (an update of the agent may drop one) gives one
line, "the agent's database has no column `C` in table `T`: the counter cannot read it; ..." (exit 2);
the add-on is tested on Hermes 0.23.6, and on 1.0.8 the install and settings steps were checked. Other
failures, such as no database at `--state-db`, exit 0. To stop it,
create the file `STOPPED` in `--dir`; delete the file to let it run again. (It writes that file itself
only for something a person must look at: one ask over 400,000 characters. The weekly cap is not such a
thing: it waits.)

**A chat that goes on after its review.** A stretch is reviewed once it has been quiet for four hours.
If more lands in it later without starting a new stretch (the agent finishing something by itself, say),
or the agent rewrites its stored text, the stretch is no longer what was reviewed. The counter then asks
that stretch again on the next run, and any later stretch whose lessons differ because of it, within the
same nightly caps; the log says how many. The earlier answer stays in the answers file, unused. Until it
is answered again, the lessons that stretch and the stretches after it gave are left out of the lessons
file and of the counts (so a check that reads the file asks about fewer lessons for a night or two;
a check that reads your own lesson file, below, keeps them all). (The
first published version stopped for good here; this one lifts such a stop by itself.)

**A session you delete.** A session the counter has already read keeps its last copy in `--dir/import`,
so its stretches and lessons stay counted; the log says how many sessions are gone from the database.
To drop them from the counts too, delete their files there. New sessions are still found when every
session it knew is gone (it keeps the latest start it has seen in `--dir/latest-start`).

**A database it cannot read** (busy for more than a few seconds, or changed by an update of the agent)
**or a `--dir` inside a git repository** (a home folder kept in git, say): nothing is counted that
night, the log line says which file and what is wrong with it, and the next run tries again.

**Using its lessons in the check.** Run the counter with `--lessons-file` (next section), keep the
lessons you agree with (`python3.12 -m satis_lessons review FILE`), and set the check's `lessons_file` to
that file. The check does not read the counter's own `review/` files. Each lesson carries the `tool` of the step
the person corrected, read from the session record, so the default gate checks only calls of those tools.
The `tool` field is always a list. A lesson about something the agent said (no tool was called), or one
whose corrected step the review did not name, has an empty list and is checked only with `gate: all`.
When a step made several tool calls, the first one is recorded.

### Asking a model of your own (early)

By default the review is asked through the `claude` command, so the short form of your chats goes
wherever that command sends it. If your agent runs on a model on your own machine and you want the
review to stay there too, give the counter a command to ask with:

```sh
PYTHONPATH=/full/path/to/satis-lesson-check /full/path/to/python3.12 -m satis_counter \
  --dir /full/path/to/agent-counter --ask-command "/full/path/to/your-model-command ARGS" --body-max 30000
```

- **What the command gets and gives.** The question arrives on its standard input (two fixed
  sentences of instruction, then the stretch of chat and the lessons so far); whatever it prints on
  standard output is taken as the answer. It is split into words here and run without a shell, in an
  empty folder: `~`, `$VARS` and pipes do not work, so give full paths. Exit code other than 0, no
  output, or no answer in 30 minutes: the stretch is asked again the next night, and `counts.log`
  says which of these it was. With `--ask-command`, `claude` is never run and `--model` and
  `--claude` are not used.
- **Any program that reads a prompt on standard input and prints the answer fits**: the command-line
  tool of a local model runner, or a five-line script of yours that posts to a local endpoint. We
  name none because we have tried none. Give it no tools.
- **Mind the context window.** One ask holds up to 300,000 characters of chat by default, more than
  most local set-ups take. Set `--body-max` to what yours holds, counting about 2 characters a token
  and leaving room for the lessons and the answer (a window of 32,000 tokens: `--body-max 30000`).
  Some runners cut a long input without saying so; the model then answers on a part of it only.
  `--count-only` prints the size of the next ask and makes no call.
- **The caps still hold** (16 asks on the first night, 6 on later ones). Your command reports no
  token counts, so the weekly cap of 1,000,000 input tokens is counted from the characters sent
  (1.8 a token), and `usage.jsonl` marks those lines `"est": true`. The weekly receipt marks those
  tokens as estimated.
- **Not measured, and it matters.** Every number on these pages comes from reviews read by Claude
  Opus 5.5. How well a smaller model finds your corrections we do not know: expect it to miss some
  and to propose some you never said. What protects you is the same as always: a lesson the review
  writes is only *proposed*; nothing reaches an agent until you keep it in `review`. If you try this,
  how many proposed lessons you kept and dropped is the most useful thing you can tell us.

## Your lessons as a file you own

The counter's own lessons file is rewritten every night from the model's reading: you cannot edit it,
and a lesson you disagree with comes back. Run the counter with `--lessons-file /full/path/to/lessons.jsonl`
and it also keeps a second file that is yours. One line a lesson, plain JSON, in a documented format
(`satis-lessons/1`; the whole contract is one page, [`lesson-format.md`](lesson-format.md), written so
that another tool can read and write the file without ours).

- **Each night's new lessons are added as `proposed`, and each time you had to say one again is noted
  on it** (`said_again`). The log gets one line of counts.
- **You say which are yours.** `python3.12 -m satis_lessons review FILE --dir <the counter's folder>` shows
  each proposed lesson, how often you said it and your own message it was read from, and asks keep or
  drop (`--list` only shows them; `--keep 3 5 --drop 4` asks nothing; `--sheet` prints them for
  your own agent to ask you once, see [`lesson-format.md`](lesson-format.md)). Kept: `"state": "kept"`.
  When you run the counter by hand and 3 or more lessons wait (or one was proposed over 14 days ago),
  its lines end with one sentence naming the `--sheet` command, at most once in 7 days; the log
  gets the line `lessons: the sheet was suggested` (no text) so it can tell. Run from cron, it does not print this sentence.
  Dropped: `"state": "retired"`, and it is not proposed again. Until then no agent is given it. A
  file written by a version before 0.1.3 had the counter's lessons as kept with nobody's yes: they are
  not given either, and the next run sets them back to proposed and says so.
- **A lesson you dropped stays dropped in other words too.** Each night the review is shown your
  retired lessons (at most 20, the most recently said first) as lessons you said no to, and a correction
  that says one again is counted as said again, not proposed again. The receipt says how many; with
  `--lessons-file`, `--said-no` prints that count alone over `--days`, nights before this version
  included. A model decides what says the same, so some can still come back as proposals.
- **What you change stays changed.** Reword a lesson's `text`; set `"state": "retired"` to stop using
  it but keep its history; delete its line and it does not come back. A lesson you typed in yourself
  (`{"id": 41, "text": "Answer in one line unless I ask for more."}`) is a lesson like the others.
- **Point the check at it** (`lessons_file`, same path) and your edits take effect at the next tool
  call: a retired lesson is no longer checked, a reworded one is what the check reads.
- **Take them to another agent.** `python3.12 -m satis_lessons block FILE` prints the kept lessons as one
  plain block for an agent that only has an instructions or memory field. On our own agent, lessons
  that were only placed in the prompt changed a tool step far less often than the same lessons asked
  as a check (1 of 10 against 6 of 10; one agent, one person), so expect little of the block. It is
  what such agents allow.
- `python3.12 -m satis_lessons check FILE` after a hand edit says by line what a reader would pass over
  (it never prints a lesson's text).
- Both commands run with this folder on `PYTHONPATH`, like the counter:
  `PYTHONPATH=/full/path/to/satis-lesson-check python3 -m satis_lessons check FILE` (any Python 3.9
  or later).

The file holds your words, so it is refused inside a git repository and is readable by you only. If
it cannot be read, or you saved an edit at the very moment the counter wrote, nothing is written, the
log says why and the next night tries again. Where this stands: built, tested on made-up lessons and
filled once from our own counter (40 lessons); no one outside the project has used it, and no agent
other than Hermes writes to it yet.

## The weekly receipt

One plain page from the files the counter and the check already wrote. No model call, nothing written:

```sh
PYTHONPATH=/full/path/to/satis-lesson-check /full/path/to/python3.12 -m satis_counter.receipt \
  --dir /full/path/to/agent-counter --check-log /full/path/to/the/check's/log_file
```

It prints, for the last 7 whole days and the 7 before them: how many times you corrected the agent,
how many of those were a mistake you had already corrected, the lessons that came back (by number),
what the check saw, asked and flagged, what the add-on itself used, and (once counted, see below) what
the agent itself cost. `--until YYYY-MM-DD` and
`--days N` choose another period; `--json` gives the numbers; `--check-log` can be left out.
Before the first night, with a cost record in the folder, the receipt prints the cost section and says
that the lessons part starts after the first night.
What the add-on itself used counts the lessons placed in the agent's prompt by the same rule as
`satis_counter.saved` (per session from the start log beside the check's log or `--starts-log`, else
at most the block from `--lessons-file` in every call), and a closing line adds up all the add-on used,
with its share of the agent's tokens when `--home` or `--state-db` is given. It claims no saving.
With no lesson file or start log given, the placed lessons read "none counted" (place is off unless
you switched it on); "not known" is kept for a file that cannot be read or days with no cost record.
`--home /full/path/to/.hermes` (or `--state-db FILE`) adds five lines
of tokens from the agent's own database, counted as the token page counts them (by the
database, so its total can differ from the cost lines, which read the log). Without it they are
left out.

With `--lessons-file FILE` (the file from "Your lessons as a file you own"; `--agent` as you gave it
to the counter, default `hermes`) the page and your file agree: a lesson that came back is named by
its number in your file and by what the file says of it now (kept, retired, replaced, or deleted),
with your wording under `--with-text`, and a short part says how many lessons the file holds, how
many this agent is given, and how the period's repeats fall on lessons you keep and lessons you
dropped. The file is only read. If it cannot be read, the page says so in one line and prints the
review's own numbers.

A sample of the page, on made-up data: [`sample-receipt.txt`](sample-receipt.txt), or
`python3.12 -m satis_counter.sample` (it is written by the same code, on a made-up folder it removes again).

The page holds counts and dates only, so you can share it as it is. `--with-text` adds the words of
the lessons that came back: that is content from your chats, so that page is for you. Two limits it
states itself: under 30 corrections in a period, a change between two periods is a count and not a
trend; and both the corrections and the flags are a model's reading, not yours.

### What the agent itself cost

The receipt can also carry the agent's own cost, by class of call. Count it first (no model call; it
reads the agent's database read-only and its `agent.log*` files, and writes `cost/runs.jsonl` and
`cost/coverage.json` into the counter's folder):

```sh
python3.12 -m satis_counter.cost --dir ~/agent-counter --state-db ~/.hermes/state.db
```

Until then the receipt says "not counted yet" and prints this command. Whichever command makes the
counter's folder (`cost`, `saved note`, `where --dir`, the counter itself) makes it readable by you
only; a folder that is already there is left as it is.

Run it from inside this folder. In a cron line, or from another folder, give the full paths:
`PYTHONPATH=/full/path/to/satis-lesson-check /full/path/to/python3.12 -m satis_counter.cost --dir
/full/path/to/agent-counter --state-db /full/path/to/.hermes/state.db`. It needs no key and no model,
and sends nothing.

`cost` then prints the section the receipt shows and one line a day (tokens and calls), for the last
7 days or `--days N`, with no finished night needed. Its options are the receipt's: `--until
YYYY-MM-DD` (the day after the last day, default today), `--prices FILE` for money, and `--with-text`
for the names of scheduled jobs.
When the home holds other profiles than the one counted, `cost` says how many, not counted here; count
one with its own `--dir` and `--state-db profiles/NAME/state.db`. With `--with-text` it also names the
models counted in the period and the one before, the names a `--prices` file has to give.

Then the receipt shows, for the two periods: all model calls; each class of call (your chats,
scheduled jobs, sub-agents, one-shots, and the agent's own side calls such as background reviews and
cache refreshes) with its share and the mean whole prompt per call; what the agent's own usage total
leaves out; and the runs that called the model and ended with nothing to report or save. Without
prices these are tokens. For money, write a price file and pass `--prices FILE` to the receipt.
The numbers below are example values that show the format, not anyone's current prices; put in
what your provider charges. The receipt prints `as_of` and `source` as you wrote them, so write
them as you would want a reader to see them:

```json
{"usd_per_million_tokens": {"<model name as the agent logs it>":
   {"input": "4", "cache_write": "5", "cache_read": "0.20", "output": "20"}},
 "as_of": "<the day you read them>", "source": "<where you read them>"}
```

What to know about it:

- `satis_counter.receipt` needs Python 3.12 or later, like the counter; `satis_counter.cost` needs
  3.11 or later, like the token page. On an older `python3` each prints one line saying so and exits
  with status 2; nothing is read or written.
- The files hold counts, model names and the names of your scheduled jobs, no message or reply. Job
  names are your words: the receipt prints them only with `--with-text` and never in `--json`.
  `cost/runs.jsonl` also keeps the name of each background task as the agent recorded it, and stays on
  your machine. The receipt names the tasks it knows (background review, cache refresh, summary, title,
  this add-on's check); all others are one line, `auxiliary: other`, on the page and in `--json`, unless
  you add `--with-text`.
- A call's time and model are written only in the agent's log, and logs rotate. The file covers the
  days the log still holds; run the command nightly (after the counter, in the same cron line) and it
  keeps the days already counted, and the calls of the log's first day that an earlier run read before
  the log rotated. Days the log had rotated past between two runs, or past a part of, are named in
  `coverage.json` under `gaps` (with the log's first day after them, which it holds only a part of), and
  `saved` counts none of them.
- While a line of the cost record does not read, `saved` counts no saving, and the receipt says how many
  such lines it left out. Run `satis_counter.cost` again: it writes the days the log still holds afresh
  and names any other day the line may be of under `gaps`. Do not delete the line by hand: its day would
  then read as one that cost less.
- It reads the log lines of the harness version named under "What it needs" on [`check.md`](check.md). If another version writes
  them differently it says so and writes nothing. On an agent that has made no model call yet it says
  "the agent has made no model call yet: nothing to count" and writes nothing.
- Every session source that is not a scheduled job, a sub-agent, a board task or a one-shot is counted
  as a chat; `coverage.json` lists the sources counted so.
- List prices are not your bill (a subscription, a discount). And a lower cost is not proof the work
  stayed as good: the page says so itself.

The page ends with an alarm, "Did the work stay as good?". It is what to look at after you change
something on the agent (a model, a shorter context):

- It says what changed between the two periods, as far as the cost record shows it: for which
  classes of call the most-used model is a different one (model names only with `--with-text`).
- It compares how often you corrected the agent, per stretch of chats, in the two periods. It
  rings when a rise that large is rare by chance alone, at most 1 time in 20: the stretches of
  both periods are shuffled between them, every way (or 20,000 fixed ways when there are too
  many), and the share of shuffles with a rise at least as large is the number printed. It needs
  5 reviewed stretches in each period.
- It does the same for mistakes that came back, counting only lessons that already existed
  before both periods. A newer lesson could not yet come back in the earlier period, so counting
  it would make the alarm lean toward ringing as lessons pile up. With a young record there is
  little to count, and the page then says the alarm cannot ring.
- Two tests on a page, read every week: it will ring by chance now and then, about once in 10 to
  20 weeks with nothing changed. Look for an alarm right after a change, or one that repeats.
- When it does not ring it says how large a rise it could have seen at all. It is a coarse
  alarm: on our own agent's week (20 stretches of chats against 10 the week before) it would
  have rung only at about three times the earlier rate of corrections. So it can miss large
  rises, and no alarm is not proof the work stayed as good. It sees only what you corrected in a
  chat, as a model read it; not scheduled jobs, not a mistake you did not notice.

### What a change to a scheduled job saved (early)

A before/after count, not an experiment. When you change a scheduled job (a pre-check, a smaller
model, a slower schedule, a shorter prompt, or you stop it), record it with the short id the token
page printed for the job:

```sh
PYTHONPATH=/full/path/to/satis-lesson-check /full/path/to/python3.12 -m satis_counter.saved note \
  --home ~/.hermes --dir /full/path/to/agent-counter --job a1b2c3d4 --what gate \
  [--from satis|elsewhere] [--day YYYY-MM-DD] [--to DAY] [--note TEXT]
```

It finds the job in the home's profiles as the token page does, brings the cost record up to date
from that job's profile (so the days before the change are in it), and appends one line to
`changes.jsonl` in the counter's folder. When the job is one of the token page's cuts, `from` is
`satis` and the line keeps the page's forecast ("would have saved N a day", a replay: the most a
pre-check could save). A forecast recorded before the page replayed counted every run that sent
nothing, also runs that did silent work, so it can be too high. Any other job is `elsewhere`
with no forecast; `--from` says otherwise either way. No forecast is kept beside a change it was not
made for: one you say is `--from elsewhere`, or another kind of change than the page's cut (a new
schedule where the page proposed a pre-check). The page is the one you read: give `--to` as
you gave it to `where`; without it, the latest of the pages ending on the change day and the 6 days
before it that names the job as a cut. When the page of the change day names the job and does not
offer it (its silent runs did more than read, or it spoke lately), no forecast is kept, whatever an
earlier page said, and one line says why. A job you stopped is read as running until the day you
give, so the page that named it still gives the forecast. A folder whose cost record was made from
another profile is refused: give each agent a folder of its own. It prints the job by its short id,
how many days of this job before the change the record holds (under 3 the page will say "not known") and the
command to run in a week. Hermes homes only.

Or write the line yourself. The file is yours:

```json
{"day": "2026-12-05", "job": "<the job's name as the cost record has it>", "what": "gate", "from": "satis", "note": "optional"}
```

`what` is one of `gate`, `model`, `schedule`, `prompt`, `stopped`, `other`. `from` is `satis` when a
Satis page proposed the change and `elsewhere` for any other; in a line you write it has no default,
so nothing is credited to Satis unless you write it. With `--home`, `job` may also be the job's
short id as the token page prints it (8 or more characters of the id); an id that starts the ids of
several jobs is refused with their count. Then, after `satis_counter.cost` has run (or with
`--home`, which brings the record up to date first):

```sh
PYTHONPATH=/full/path/to/satis-lesson-check /full/path/to/python3.12 -m satis_counter.saved \
  --dir /full/path/to/agent-counter [--home ~/.hermes] [--before-days 14] [--whole-before] \
  [--until YYYY-MM-DD] [--check-log FILE] [--lessons-file FILE] [--place-sections 1] [--with-text] [--json] [--write]
```

For a job whose first change carries the page's forecast, one line sets it beside what was
measured: the median a day the after days saved, over how many days, and how many were below every
day before (with fewer than 3 days after: too few to compare). Two numbers side by side, no verdict.
The line compares cost-weighted tokens when the forecast carries them (a line `note` writes now),
else tokens (an older line), and says which. For a job that did not run every day the page forecast
a saving a run: the line then sets it beside what the after days saved in all and how many runs they
had, by the same rules. A forecast recorded beside a change it was not made for (one from elsewhere,
or another kind of change than the page's cut) is not compared, and one line says so.

Beside each day's tokens and saving, the page gives the same cost-weighted: each token weighed by
its list-price ratio to fresh input (cache read 0.1, cache write 1.25, output 5; a cache read at its
model's own ratio where the price page lists one, as on the token page below); not your bill. A change that cuts cache reads saves many tokens but little cost; one that
stops cold cache writes saves more cost than its tokens say. `--json` and `--write` keep every
earlier key and add the cost-weighted ones (`weighted`, `weighted_median`, `saved_weighted`).

It reads `cost/runs.jsonl`, `cost/coverage.json`, `changes.jsonl` and the nightly review's
`usage.jsonl`; it calls no model. For each changed job it prints its tokens and fires (runs) a day
on up to 14 covered days before the first change (least, median, most), each day after it with the
changes in force, and what each day saved against the before days' median (it can be negative).
A job's day counts its scheduled runs and their side calls (the agent's auxiliary lines with the
run's mark, counted on the run's day), as the token page's forecast does.
A job that did not run on every before day is measured against the before days' mean instead (their
median would be 0, or one run's size): the page says so, its forecast line gives the mean a day
saved, and it counts no days below every before day. Its lines give how many runs the after days
held beside how many the before days' rate gives; when they differ by a whole run or more, one more
line says the mean moves with that count (a short window).
A job with no run under its name on 3 or more after days, while a job name new since the change is
in the record, is not counted: it may have been renamed (jobs are matched by name), so record the
change again under the new name. A job you noted `stopped` beside the page's forecast for a
pre-check or a smaller model gets one line saying the forecast was for that cut, not for stopping. A day in the record's `gaps` (its log was
gone in whole or in part, or a line of it did not read) is in neither window, and the page names those days. Nor is a day on which the job ran and used no tokens: such a run failed or
was refused, which is not a saving, and one line says how many days were left out for it.
Without `--until` it stops the day before the record's last day, which the nightly count leaves
a part of a day. The day of a change is in neither window; a second change on the same job is credited together with
the first from its day on, never split. A job's before days start at its first day in the cost
record (a job made halfway through the record did not run 0 times before it existed); with fewer
than 3 of them the job is listed as "too few days before" and is in no sum. The before days stop at a
change of schedule the record shows: two days in a row (of those with a run) with more than twice, or
fewer than half, the runs a day of the 3 days nearest the change (their median) and all days before
them are left out, and the page says how many. This is not looked for when the job did not run on each of those 3 days, and
`--whole-before` counts every before day. With `--home`, a job that is paused or finished there now,
with no change noted `stopped`, gets one line saying that its days without a run since then read as
saved. It counts the days below every before day apart: a day inside the before
days' spread is not told from an ordinary day. The sums are split by where the changes came from
(`satis`, `elsewhere`, or `both` when a job's changes in force include both). The last lines set the
add-on's own use on the days credited to Satis against the saving, in three parts. The nightly
review: its tokens, from `usage.jsonl`. The check: its asks before a tool call and about how many
tokens their prompts held (from characters), from its log (`--check-log FILE`, its `log_file`
setting); a check that ran out of time before the model was asked is no ask, here and on the receipt. The placed lessons: when the start log (`starts.jsonl` beside `--check-log`) can be read,
the characters placed in each session, as tokens, times that session's model calls on those days (a
session given no lessons counts nothing); only without it, the upper bound that follows. At most
the characters of the block the add-on builds from your lesson
file as it is today (`--lessons-file FILE`; `--place-sections 2` when you place two sections), as
tokens, times the agent's model calls on those days in the cost record (auxiliary calls left out).
Characters become tokens at 1.8 characters a token (the receipt's rate; the token page uses 4, so
this counts the add-on's use higher, never lower). That is an upper bound: after a session's first call the block is mostly read from the cache, and
the file may have held fewer lessons then. A part whose file is not given, or is not there, reads
"none counted" and names its default (the check and place are off unless you switched them on; the
nightly review has not run with that folder): no file means nothing to count, not a hidden cost. A
part whose file cannot be read is "not known"; so are the placed lessons when the cost record holds
no call of the agent on those days ("no cost record for these days yet: run `cost` first"), never a
count of 0. The receipt follows the same rule. The net line is the saving less the parts that are
known, and names the parts left out under "no file given, none counted" or "left out, not known". The check's answers are not counted: its log does not record them.

What it does not say: that the change caused the drop (a job's work varies from day to day, and
nothing was held back to compare), money (tokens only; a model change shows as tokens), or that the
work stayed as good. The schedule rule looks at runs a day only; a job that kept its schedule and
changed its work is not seen. The factor of two is our choice, from one real case. The schedule rule
passes over days with no run, so a job that was paused and came back at the same rate keeps its pause
in the before days. Jobs are `j1`, `j2`, ... unless you add `--with-text`. `--write` keeps
`saved/days.jsonl`, one line per job and day after a change, each with the job's name (your own, so
the file is readable by you only).

### Where the tokens went

One screen to read on the first day, before any nightly review, and again after you cut something.
It needs no counter folder:

```sh
PYTHONPATH=/full/path/to/satis-lesson-check /full/path/to/python3.12 -m satis_counter.where \
  --home /full/path/to/.hermes [--days 14] [--to YYYY-MM-DD] [--with-text] [--all]
```

**What it reads.** Every profile of the home: the home itself and each `profiles/<name>/` folder (a
folder whose name starts with a dot, such as the harness's folder of deleted profiles, is not a
profile). In each: the database `state.db`, opened read-only, for the tokens; `cron/usage_audit.jsonl`
(one line for each run of a scheduled job) and `cron/jobs.json` (which jobs are live, and which have
a pre-check, and the dates in their instructions, found by their shape) for the jobs; and `logs/agent.log*` only for the calls a plan refused. Of the home: the
task board `kanban.db` (one for the whole home, shared by every profile; a `kanban.db` in a
profile's folder is read too), opened read-only, its table `task_runs` only: which task was started,
for which profile, when, and whether the plan turned the start away. Never a task's title, summary
or error. A refused call is counted once by its session (the harness writes a line for each retry,
and the lines of many sessions can share one thread); a line with no session counts by its thread.
Where a home has no per-run file, a run's stored replies are read in memory to find the last one, and none
is kept or printed; it "sent nothing" when it is `[SILENT]` alone, at its start or on its own last line, or when the
whole reply is `NO_REPLY`, `NO REPLY` or `SILENT`. The same database reached twice, also under a second name, is read once. A profile that is a link to a folder outside
the home is counted, because the agent runs it as one of the home's own; the page says how many there are. Opening never leaves a side file beside a database.
It calls no model and uses no network. `--state-db FILE` reads single databases instead of a home
(then the task board is not read).

**What it prints**, for the last 14 days (`--days`, up to `--to`, default today). The page is one
screen (about 50 lines) of 100 characters:

1. Who is refused by their plan now: each agent with refused calls in the last 24 hours and the last
   one under 6 hours ago. A refused call is a call a provider turned away for a rate or usage limit
   (HTTP 429); the retries of one call are counted once. Under each, what keeps retrying against
   that plan, the larger first: the task-board tasks whose starts were refused in the last 24 hours
   (how many tasks, how many starts, about how often a task is started again), and its live
   scheduled jobs that ran in the last 24 hours (those with failed runs, when any failed), three
   named and the rest counted ("and 1 more"). Then one sentence you can say to whoever runs the machine: block these tasks until the
   plan resets. **A job is named for pausing only when the record ties it to the refusal:** a refused call
   was made in one of its own runs; or, when the log does not say whose the refused call was, it was made
   during one of its runs that failed, on that run's plan. That a job only ran is no tie,
   since pausing the wrong one stops useful work: the page then says that the refused calls came from other
   work, or what it does not know, and prints no command to pause it. An agent refused now cannot do it itself, so it is never the
   one asked; when another agent read here had no refused call in the last 24 hours, the sentence
   offers to ask that one. Then the exact commands for that person, every one of them and never
   "and N more" (a task or job left out keeps knocking): `hermes kanban block <task id>` for each
   task (the board needs no profile) and `hermes cron pause <job id>` for each such job of the home's own
   agent (`hermes -p <profile> cron pause <job id>` for another, with `--with-text`; without it the
   page says the command names the profile). Under them, the commands that undo them once the plan
   answers again: one `hermes kanban unblock <task id> ...` with every task, and `hermes cron resume
   <job id>` for each job. A blocked task and a paused job stay so: a weekly limit can take days to
   reset, and nothing restarts them by itself. When no command can be printed, neither line is.
   `hermes kanban block` was seen in the harness's 0.23.6 help and has not been tried by us; that
   `hermes kanban unblock` takes several ids at once is not verified.
2. The tokens a day per plan (the provider name the agent records for each call; `plan 1` when that
   name could be private) over the last 3
   days, with each plan's share of them, split by who asked for them: you typing, handed on (work
   one agent handed to another: the task board, helpers), scheduled, and on its own (work an agent
   started by itself: reviews, titles, summaries, this add-on's check). Beside it, each plan's total
   over all the days of the page. A plan with nothing in the last 3 days shows 0 and no share.
   Here and below, "the last 3 days" are the 72 hours up to the window's end (or up to now), not
   three calendar days: a page read in the morning would otherwise count that morning's few hours
   as a whole day, and every "a day" figure would come out low. A page of one or two days (`--days 1`
   or `2`) has no third day: it says "the last day" or "the last 2 days", and counts over those.
3. What could be cut, at most three lines, each with one sentence to say. Nothing is offered whose
   spend in the last 3 days is about zero (under 1% of the home's tokens a day). First, a live job
   with at least 10 runs in the window of which at least 80% sent nothing, and whose silent runs only
   read (add a pre-check, or tighten the one it has).
   **Sent nothing is not did nothing.** A run that ends with the agent's "nothing to report" mark sent
   you nothing; it may still have written a file or kept a record. So the page reads, from the agent's
   database, the names of the tools each silent run called (never what they were given), and a run
   counts only if it **only read**: every call was one of `read_file`, `search_files`, `web_search`,
   `web_extract`, `x_search`, `session_search`, `skills_list`, `skill_view`, `vision_analyze`,
   `video_analyze`, `a2a_discover`, `a2a_list`, `a2a_history`, `kanban_show`, `kanban_list` or
   `kanban_attachments`, or it called none. Any other tool counts as having done something, a shell
   command always, since its name does not say whether it wrote; so does a review the agent ran on that
   run afterwards, which may write its memory. A run whose calls cannot be read does not count either.
   The per-fire file does not say which session a run was: it is found by the run's end and length;
   where more than one can be it, the run counts only if all of them only read. A side call of a task
   the page does not know (a plugin's) makes a run not known either.
   **The figure is a replay, not a promise:** what the job's runs that only read cost in the last 14
   days, a day (over the days the record holds, if fewer), with the last 30 days beside it, whatever
   `--days` is. When those runs cost less a day over the last 3 days, the figure is that lower one, so
   that a job which runs less often now is not forecast by its past; when it is under four fifths of the
   14-day figure, the line says both. Each run costs what its own session cost, its side calls included. It is the
   most a pre-check could have saved: the pre-check has to tell those runs beforehand, and the line
   names the tools they read with, which is where it would have to look. With it stands the share of the
   home's cost a day; the largest share first. A job with fewer than 3 such runs in 14 days, or none in
   the last 3, is not offered; one line after the cuts says why (at most two such jobs, every one with
   `--all`). A job that only runs a script now is never offered. With `--shadow-log`, what a pre-check
   did in shadow decides: if it would have silenced a run that said something, or skipped none of at
   least 20 runs, its job is no cut and the line says so. The page
   cannot know which kind of job it is: where only the model can tell (it searches and judges
   itself), a pre-check cannot help, and the line says so: run the job less often, or name the
   sources it should read. A job that ended at least 4 runs in the last 3 days and said something in
   half or more of them is not offered: its work may have started, so one line after the cuts names
   it instead (at most two such jobs). Nor is a job that failed more often in the last 14 days than it
   ran quietly: mend the failures first. When a cut's job has dates in its instructions, the cut says
   so, and whether the latest is past or later. A rule that already says when to stay silent is the
   pre-check. A job whose latest date is within the next 14 days is not offered, as a cut or as a
   trade: it may be about to end, and a saving on it could not be measured. Under a trade the
   sentence on dates does not speak of a pre-check: with all dates past it says to check that the job is
   still wanted. A job that
   ran on fewer than 2 of those days is not given "a day": its saving is said per run, with how many
   runs and on how many days. Then the live job that takes the most tokens a day now (one that runs
   daily; not one named above, not one that mostly fails), as a trade with no saving figure: what it
   takes a day, its share of the home's cost a day, and on which model (as the harness's per-fire
   file records it; when only the jobs file names one, the line says `set to <model> now`, since its runs
   may have used another, and does not say what another model would cost); when no such job runs
   daily, the one that takes the most a run, with its runs. A smaller model would cost less a run at
   the risk of worse work, and you decide. An agent refused now is asked once its plan resets.
   Background reviews are a choice of their own, under `--all`. A run that failed is never "sent
   nothing". Nothing found: one line says so.
4. A few words, and a pointer to `--all`.

**A share of the home's cost.** Every token counts alike in a token count, but they are not priced
alike: a cache read lists at a tenth of a fresh input token or less, a cache write at 1.25 times,
output at about 5 times. So each cut also says what part of the home's cost a day it is (a pre-check's
over the days of its replay; a trade's over the last 3), and the cuts are ranked by it; tokens stay where they were. One line under the cuts says
what the weights are: "Cost shares weigh each token by its list-price ratio to fresh input (cache
read 0.1, cache write 1.25, output 5). A share of cost, not your bill." A cache read is weighed by its
model's own ratio where the provider's price page
(https://platform.claude.com/docs/en/about-claude/pricing, read 2026-12-21) lists one: 0.025 or 0.05
on the models named in `satis_counter/weights.py`. The line then says so: "cache read 0.1, or 0.05
on the models whose price page lists that". A model not in that list is weighed at 0.1. On the
Claude Code page, a claude-haiku-5-5 call with a prompt over 100,000 tokens is weighed 5 times, as
it is priced. For money, write a price file and pass `--prices FILE` to the weekly receipt.

**A session counts whole on the day of its last call.** The agent's database keeps one total for a session and
model, not one a day. So a chat of three weeks that you used this morning is in the last 3 days with all its
tokens. When a tenth or more of those tokens are in sessions that began earlier, the page says so under the table
("Up to 75% of these tokens may be older than the last 3 days"), and so do `--share` and "Since the last page". How much of it
is really older the database does not say. The figures of a job's runs and of Claude Code do not have this.

`--all` adds: each agent and what was read for it (rows that began before the window, lines that
did not read, refused calls in the log), and the task board (read, with its starts and refused
starts in the window, or why not; named boards under `kanban/boards/` are counted, not read); the
task board's last 24 hours, per agent: its tasks with a refused start, their starts and ids (an id
not of the harness's shape only with `--with-text`), and the refused starts of a profile that is
not an agent read here; tokens by agent, by session source and by "on its own" task, how much
was read from the cache, and what the cache reads are of the tokens and of their cost; every job that ran, live first, then paused, finished and one-off, with its
runs, the runs that sent nothing, how many of those only read (blank for a job with no silent run), the
runs that failed, and "a day" only for a live job that ran daily (under the table, one line names the
tools the runs that sent nothing called, the 12 most called with their number of calls; a tool that is
not the harness's own is only counted, as "other tools", never named, and runs whose calls could not be
read are left out; the
runs with no stored reply are one line under the table; a run whose per-fire line does not say
whether it was silent is counted there too, never as "sent nothing" or "said something"; with `--with-text` the job names are listed
under it); the background reviews' tokens in the window and a day in the last 3 days, with the
setting that turns them off (`auxiliary.background_review.enabled` in the agent's `config.yaml`) and
what that costs: automatic memory and skill saving after a chat stops; with `--since DAY`, each job
before that day and from it on (DAY is a day of the page); the median first call on each agent's main model, from the log;
this add-on's own share; the words (refused start: a start of a task-board task that the plan
turned away; one start can hold several refused calls); and what the page does not know. `--runs
FILE` shows a `cost/runs.jsonl` the cost command wrote, under `--all` only. Every line, with any
option, fits 100 characters.

Job names and profile names are your words: they are printed only with `--with-text`. Without it a
job is `job` and the first 8 characters of its id (in a sentence: "a job of agent 1 (id a1a1a1a1)"),
and a profile is `agent 1`, `agent 2`, numbered by tokens, largest first. A job whose name the
harness made from the start of its prompt prints its id even with `--with-text`. A task id of the
harness's shape (`t_` and 8 hex digits) is printed; another only with `--with-text`. No path,
session title, task title, prompt or reply is ever printed (of the dates in a job's instructions, only
the latest, and only with `--with-text`); a model name only as the harness's
per-fire file records the model a job ran on. A plan, a session source and a background task are names the
agent recorded, and such a name can be private. It is printed as recorded only when it is up to 48 letters,
digits and `.`, `_`, `:`, `+`, `-`, with no space, `/`, `\` or `@`. Any other is `plan 1`, `source 1` or
`task 1`, numbered by tokens, largest first, the same number everywhere on one page and in `--json`; with
`--with-text` the recorded words are printed, cut to 22 characters. A private name in the plain shape
is printed as it is: look at the plans before you share the page.
A number too large to be a count (over 10^15 tokens, or more than 18 digits in a log line) is not read:
its line is left out, and `--all` counts it. A time outside the years 2000 to 2100 is no time.
Nothing is written unless you give `--dir FOLDER`: then the page, as printed, also goes to
`FOLDER/where/where-<day>.txt` (readable by you only).

With `--dir` the page also keeps `FOLDER/where/last.json`, per job: a salted hash of its id, its short
id, pre-check yes or no, live or not, runs and tokens a day over the last 3 days, and whether the
page named it. No name is kept. The next run with `--dir` prints "Since the last page": each job
named then that has since gained a pre-check, been paused or been removed, its tokens a day then and
now. A record under a day old is kept as it is, so two runs in a row compare with the same one.
The record also holds the tokens a day by who asked over those 3 days, and the section sets them beside
today's, so a page that names no cut still says a week later what changed. It is what was used: less is
not a saving by itself. When another number of agents could be read, they are not compared. The record
holds a mark of its home too (a salted hash of the paths of the databases read, never a path): a record of
another home is not compared at all, the page says so in one line, and it is not replaced while it is under a
day old. Give each home its own `--dir`. A record written before the mark is compared when at least one of its
jobs is in this home. A record over a day old is replaced at each run: for a comparison over
a week, run it today and in seven days, not in between.

**What it does not know.** How large your plan's window is, and how it weighs cached tokens; what a
job looks at, and whether the work would hold after a cut; a refusal the harness got past at once
(another key, a fallback). The weekly receipt counts from the log and this page from the database,
so their totals can differ. The page does not see a job that another job will pause, and it does not
understand what the dates in a job's instructions mean: it only says they are there. Half of four runs
is our choice, from one real job. A row of the database counts on the day of its last call. An agent whose
task-board starts were refused but that has no log is not under "Refused now" (see `--all`).

A sample, on made-up data (three profiles, one whose database cannot be read, and a task board):

```
Where the tokens went: 10 days, 2026-12-01 to 2026-12-10 (the agents' own record)
Refused now: agent 2 on plan plan-b: 30 refused calls in the last 24 hours, latest 1 hour ago.
  2 tasks on the task board were started 30 times in the last 24 hours (about every 7 minutes);
    every start was refused.
  Scheduled jobs that failed in the last 24 hours: job 9a9a9a9a (6 of 6 runs failed).
  Tell whoever runs this machine: block these 2 tasks and pause this job until the plan resets.
    (The page cannot write the command to pause the job.)
  For that person:
    hermes kanban block t_0b0b0b01
    hermes kanban block t_0b0b0b02
  To undo once the plan answers again (a weekly limit can take days; until then these stay stopped,
    and nothing restarts them by itself):
    hermes kanban unblock t_0b0b0b01 t_0b0b0b02
Refused now: agent 1 on plan plan-a: 12 refused calls in the last 24 hours, latest 4 hours ago.
  3 tasks on the task board were started 12 times in the last 24 hours (about every 7 minutes);
    every start was refused.
  Scheduled jobs that failed in the last 24 hours: job e6e6e6e6 (2 of 2 runs failed).
  Tell whoever runs this machine: block these 3 tasks and pause this job until the plan resets.
  For that person:
    hermes kanban block t_0a0a0a01
    hermes kanban block t_0a0a0a02
    hermes kanban block t_0a0a0a03
    hermes cron pause e6e6e6e6e6e6
  To undo once the plan answers again (a weekly limit can take days; until then these stay stopped,
    and nothing restarts them by itself):
    hermes kanban unblock t_0a0a0a01 t_0a0a0a02 t_0a0a0a03
    hermes cron resume e6e6e6e6e6e6
(The last 24 hours and "ago" on this page are counted up to the end of 2026-12-10, the --to day.)
Not read: agent 3. The reasons are under --all.

Tokens a day by plan over the last 3 days, and who asked for them (M = million, k = thousand):
  plan               a day  share  you typing  handed on  scheduled  on its own  all 10 days
  plan-a              1.4M   100%           0          0       1.4M           0        11.8M
  plan-b                 0      -           0          0          0           0         900k
  plan not recorded      0      -           0          0          0           0           2k
  total               1.4M   100%           0          0       1.4M           0        12.7M
  Handed on: work one agent handed to another (the task board, helpers). On its own: work an agent
  started by itself (reviews, titles, summaries, this add-on's check).

What could be cut (tokens a day; largest share of cost first, a trade last):
  1. Would have saved 550k a day: in the last 14 days 44 of 48 runs of a job of agent 1 (id
     a1a1a1a1) sent nothing and only read (2.2M tokens). The record holds 4 days of it. About 39%
     of this home's cost a day. This is the most a pre-check could have saved: it has to tell these
     runs beforehand. They read with: read_file 44. Once agent 1's plan resets, ask it to add a
     pre-check to this job so it wakes the model only when there is something to say. If only the
     model can tell (it searches and judges itself), a pre-check cannot help: run the job less
     often, or name the sources it should read.
     Try it in shadow first (it stops no run). A pre-check is a script whose last printed line is
     {"wakeAgent": false} to skip a run; python3.12 -m satis_counter.shadow starter writes one for
     you. With yours in place of YOUR_CHECK.py:
       python3.12 -m satis_counter.shadow wrap --job a1a1a1a1a1a1 --check YOUR_CHECK.py
  2. Would have saved 100k a day: in the last 14 days 11 of 12 runs of a job of agent 1 (id
     b3b3b3b3) sent nothing and only read (1.1M tokens). The record holds 10 days of it. About 9%
     of this home's cost a day. This is the most a pre-check could have saved: it has to tell these
     runs beforehand. They read with: read_file 11. Its pre-check lets these runs through: once
     agent 1's plan resets, ask it to tighten it.
  3. A trade, not a saving: a job of agent 1 (id f2f2f2f2), the largest routine job, takes 120k
     tokens a day (last 3 days) on large-model-1. About 8% of this home's cost a day. A smaller
     model would cost less a run, at the risk of worse work: your call. To try it, once agent 1's
     plan resets, ask it to run this job on a smaller model.
  Agent 1, 2, ...: the profiles of this home; --with-text prints their names.
  To hand a cut to your agent: add --ask 1 (or 2, 3) to this command; it prints a message to paste.
  Cost shares weigh each token by its list-price ratio to fresh input (cache read 0.1, cache write
  1.25, output 5). A share of cost, not your bill.

Tokens: the pieces of text a model reads and writes; a plan counts them against its limits.
Plan: the provider account an agent's calls are billed to, as the agent records it.
Sent nothing: a run that ended with the "nothing to report" mark. Only read: no other tool call.
Refused call: a call a plan turned away (HTTP 429); the retries of one call count once.
The rest (every job, each agent, this add-on's share, what the page does not know): --all
To tell us what your home looks like (numbers only, safe to paste): add --share
```
A sample on two made-up agents: [`sample-where.txt`](sample-where.txt), or `python3.12 -m satis_counter.where --sample`.

`--share` prints the page's numbers as a short block instead ([`sample-share.txt`](sample-share.txt), on the same
made-up agents); it holds no name, no path and no text, and pasting it in an issue on the
[project's repository](https://github.com/satis-research/satis-lesson-check/issues) is the quickest way to tell us
what the page found.

**After you cut something.** Record the change the day you make it, with the short id this page printed
for the job: `saved note --job <short id> --what gate` ([the command](#what-a-change-to-a-scheduled-job-saved-early)).
A week later `saved` sets the days after the change beside the days before it.

### Handing a cut to your agent (`--ask`)

`--ask N` on the token page's command prints only a message, from cut N of the page (1 is the first), for
you to paste to your own agent. It asks the agent to do the week for that cut: write the pre-check, run
it in shadow, show you the report, switch it on only after your yes, record the cut, and send you the
`saved` page seven days later. Before any of it the agent is asked three things: whether the job ends or is
paused within 14 days (then stop: nothing could be measured), what its silent runs did (if skipping them
would lose something, then stop), and whether the job's own instructions
already say when to stay silent (then that rule is the pre-check). When the page saw dates in those
instructions, the message's reason says so. For a job that already has a pre-check
it asks for a tighter one, the same way; for one whose pre-check runs in shadow now, only for what is
left: the report, your yes, the record and the page. For the trade it asks for the job's last three results first, then on your yes for the smaller model,
the record and the page. The message goes to standard output, so it can be piped to a clipboard; one line
before it, on standard error, says which agent it is for.

The page itself still writes nothing, sends nothing and calls no model: it prints text, and you decide
whether to send it. Once you send it, your agent's own model reads it: the counts and the job's full id,
which the agent already holds. Job and profile names are in it only with `--with-text`. It does not go
with `--json`, `--all`, `--dir` or `--reader claude-code`.

Nobody outside the project has used it yet, and nobody has shown that an agent carries it out well. Read
it before you send it. On the made-up agents, `python3.12 -m satis_counter.where --sample --ask 1` prints:

```
Please make one change to a scheduled job for me, over about a week, in the five steps below.
Run the commands below in the folder of the add-on, satis-lesson-check (the one that holds
satis_counter).

The job: 8e41d06c5a2f
Why: on my token page of 2026-12-01 to 2026-12-10, a pre-check would have saved 440k a day: in the
last 14 days 55 of 60 runs of this job sent nothing and only read (2.2M tokens). The record holds 5
days of it. That is the most it could have saved. They read with: search_files 55, read_file 55.

First, tell me: does this job end, or does anything pause it, in the next 14 days? If so, say when
and stop here: a cut on a job that is about to stop cannot be measured.

Then look at what this job's silent runs did (files written, records kept, messages sent). Add the
pre-check only if skipping them loses nothing; if it would lose something, tell me what and change
nothing.

Then read the job's own instructions. If they already name when it should stay silent (dates,
hours, a condition you can check without a model), the pre-check is that rule: write it as the
script of step 1 and tell me which rule you used. Only if there is none, write a check of the kind
step 1 describes.

Step 1: Write a pre-check for this job: a script that decides without a model whether there is
anything for the job to look at. Save it in ~/.hermes/scripts: Hermes runs a job's script from
there and nowhere else. Its last printed line is {"wakeAgent": false} to skip a run and
{"wakeAgent": true} otherwise. If only you (the model) can tell whether there is something to say,
stop here, tell me so, and suggest how often the job should run instead.

Step 2: Do not switch it on. Put it in shadow: run this, with the path of your script in place of
YOUR_CHECK.py,
  python3.12 -m satis_counter.shadow wrap --job 8e41d06c5a2f --check YOUR_CHECK.py
Copy the wrapper file it prints into ~/.hermes/scripts and set the job's script to that file's
name. In shadow every run still happens. After the next run, check that the shadow log it named
holds a line; if not, set the job back as it was and tell me.

Step 3: When the report command that wrap printed says it has seen enough (20 runs, 3 of them runs
that said something), send me what it prints, as printed, and ask me whether to switch the
pre-check on. Check it once a day until then.

Step 4: Only after my yes: set the job's script to the pre-check's own file name in place of the
wrapper's, then run
  python3.12 -m satis_counter.saved note --home ~/.hermes --dir ~/agent-counter --job 8e41d06c --what gate

Step 5: Seven days after that, run
  python3.12 -m satis_counter.saved --home ~/.hermes --dir ~/agent-counter
and send me the page as printed.

Schedule steps 3 and 5 yourself, so I do not have to remember them. Change nothing else about the
job, and tell me if any step fails instead of working around it.
```

### A pre-check in shadow (early)

Before a pre-check stops runs, you can check it does not stop the ones that say something. In
shadow, a wrapper runs your pre-check at every tick, writes down what it would have done and wakes
the model anyway: it stops no run. Past runs cannot be replayed, so the record builds from now on. With your own job id, pre-check and folder in place of these made-up ones:

```sh
python3.12 -m satis_counter.shadow wrap --job 8e41d06c2b5a --check ~/prechecks/digest.py
mkdir -p ~/.hermes/scripts && cp ~/agent-counter/shadow/satis_shadow_8e41d06c.py ~/.hermes/scripts/
python3.12 -m satis_counter.shadow report --log ~/agent-counter/shadow/satis_shadow.jsonl --audit ~/.hermes/cron/usage_audit.jsonl --home ~/.hermes
```

With `uv` and no clone, `satis-shadow` is the same command: `uvx --from git+https://github.com/satis-research/satis-lesson-check satis-shadow wrap ...` (also `report` and `starter`).

`wrap` writes the wrapper, and its log beside it, into `shadow/` in the counter's folder (`--dir`,
default `~/agent-counter`), which stays when you remove the add-on folder; `--out` names another file.
Its name must be `satis_shadow_<name>.py`: that is how the token page tells it from a pre-check.
**Hermes runs a job's script only from the `scripts` folder of the job's own profile** and refuses any other
path (a link that leads out of it too), so copy the wrapper there: `~/.hermes/scripts/`, or
`~/.hermes/profiles/NAME/scripts/` for a job of a named profile. Then set the job's script to the file's
name to start (`wrap` prints both), and back to stop. The log stays where it was. Each tick adds one line
to the shadow log: `ts`, `job`, `would_wake`, `reason`, `ms`. Never the pre-check's output, a name
or a path. The report sets each tick against the run that followed it. The report needs 20 runs, 3 of
them runs that said something; until then it says about how many more days at the job's own rate. A run
that failed does not count, nor one whose line in the per-run file does not say whether it was silent
(the report says how many such lines it left out). A run
that said something and would have been silenced ends the wait at once: do not switch it on.

A run that sent nothing may still have done its work: written a file, kept a record. With `--home` (your
Hermes home, read-only) the report also looks at which tools the runs it would have skipped called, by
the token page's own rule. If any of them wrote, sent or ran something, it is "not safe to say": the
report says how many and on which days, and you look at what the job did then. The same if a run's calls
cannot be read, if a tick it would have skipped cannot be tied to one run for certain (no run found, two
runs in its time, a run whose length is not recorded; the newest tick is let off, its run may still be
going), or if a skipped run's line does not say whether it was silent. A tick is set against the run that
started at it, however long that run took. What it cannot tell: a command's name does not say whether it wrote, so a skipped run
that ran a command always counts, and is always yours to look at. Without `--home` silent work is not
checked, and the report says so instead of "safe on this record".

With enough runs, none that would have been silenced and none that did silent work, it is safe on that
record, and you copy your pre-check into the same folder and
set the job's script to its file name instead of the wrapper's. The token page
takes `--shadow-log` to show the same verdict under its cuts. Before the first tick the report says
"no tick yet: the wrapper has not run", and what to check; ticks that span under a day are "within one
day".

Not shown on a real harness yet.

**The numbers as JSON.** `--json` prints one object instead of the page (`--dir` also writes
`where/where.json`, not the `.txt`). Top keys: `schema` (`satis.where/1`), `from`, `to`, `days`,
`totals`, `by_kind`, `agents`, `jobs`, `refused`, `cuts`, `spoke_lately`, `not_offered`,
`silent_run_tools`, `silent_runs_without_calls`.
- `totals`: `tokens`, `cache_read`, `may_be_older` and `may_be_older_3_days` (tokens of sessions that began before the page's days, and before the last 3), `agents_read`, `agents_not_read`, `linked_profiles` (of the profiles read, those that are a link to a folder outside their home).
- `by_kind`, one per plan: `plan`, `you_typing`, `agents_for_agents`, `scheduled`, `background`, `total`.
- `agents`: `agent`, `read`, `problem`, `tokens`, `before`, `fallback` (sessions in these days read from their own totals: they had no per-call row, or one with no count), `fire_file`, `fire_lines_without_outcome` (runs in these days whose per-fire line does not say whether the run was silent), `jobs_file`, `refused_24h`, `refused_in_log`.
- `jobs`: `job`, `agent`, `status`, `pre_check`, `runs`, `said_nothing`, `said_something`, `failed`, `no_reply_stored`, `tokens`, `silent_tokens`, `days`, `only_read`, `acted`, `unseen` (the runs in `said_nothing`, by what they did).
- `refused`: `agent`, `plan`, `calls_24h`, `last_seconds_ago`, `refused_now`, `only_failed`, `jobs` (`job`, `runs`, `failed`).
- `cuts`: `rank`, `kind`, `job`, `agent`, `saves_a_day`, `takes_a_day`, `saves_weighted_a_day`, `takes_weighted_a_day`, `share_of_cost`, `said_nothing`, `runs_ended`, `said_nothing_all_days`, `runs_ended_all_days`, `model`, `model_from`, `saves_a_run`, `takes_a_run`, `replay`, `replay_long`, `names_dates` (`null`, `"past"` or `"later"`; with `--with-text` also `latest_date`). The `_all_days` pair counts the page's days, the pair before it the last 3. The weighted figures are tokens weighed by list price (whole numbers); `share_of_cost` is their part of the home's weighed tokens a day over the same days, from 0 to 1, to 4 places; each is null where its token figure is. For a pre-check, `replay` holds what `saves_a_day` is made of (the last 14 days: `days`, `runs_ended`, `only_read`, `acted`, `unseen`, `tokens` of the runs that only read, `days_held`) and `replay_long` the same for 30 days; both are null for a trade. `saves_a_day` is the lower of `replay_a_day` (the last 14 days) and `recent_a_day` (the last 3); `a_day_from` says which: `"replay"` or `"recent"`. The three are null for a trade. A cut the page words "a run" (its job does not run daily) has no figure a day: every `_a_day` key, `a_day_from` and `share_of_cost` are null, and `saves_a_run` (a pre-check) or `takes_a_run` (a trade) holds the number the page prints; both are null for a cut said a day. `model_from`: `"run"` when a run's own line gave the trade's `model`, `"setting"` when only the jobs file names it, else null.
- `spoke_lately`, every job not offered because it spoke lately: `job`, `agent`, `quiet`, `told` (the page's days), `recent_quiet`, `recent_told` (the last 3).
- `not_offered`, every mostly silent job that is no cut by the rule, and a job that would be the trade but may be about to end: `job`, `agent`, `reason` (`silent_work`: too many of its silent runs wrote, sent or ran something; `not_read`: they cannot be read; `too_few` in 14 days; `ends_soon`: its instructions name a date in the next 14 days; `mostly_fails`: more failed than quiet runs in 14 days; `shadow_silences` and `shadow_skips_none`: its pre-check in shadow) and `replay` (null when it was not read).
- `silent_run_tools`, the tools the runs that sent nothing called in these days, most called first: `tool` (the harness's own name; every other tool together as `"other"`, last), `calls`, `runs`. `silent_runs_without_calls`: how many of those runs called none. Runs whose calls could not be read are in neither.

Names (`name`) only with `--with-text`, absent otherwise. Ids are the page's short ids; agents are the
page's numbers; a `plan` follows the page's rule for recorded names; token counts are whole numbers. Within `satis.where/1` keys are only added. A key renamed or removed makes `satis.where/2`.
### A starter pre-check (early)

`python3.12 -m satis_counter.shadow starter` writes a pre-check for you: one small Python file that
asks before each run of a job "has what this job looks at changed since its last run?" and lets
the model sleep only when the answer is surely no. Three kinds:

- `--kind command --command 'CMD'`: runs your command (30 seconds at most); wakes when its output
  changed.
- `--kind files --path FILE_OR_FOLDER` (more than one allowed): wakes when a name, size or time
  changed (or another file took their name), three levels deep, at most 5,000 entries. Contents are not read. After a run on which
  something could not be read, the next one wakes too. A link is watched as a link:
  it wakes when the link leads somewhere else, when the size or time of what it leads to changed, and when
  it leads to nothing. The path you gave may be a link to a folder; a link to a folder found inside a
  watched folder is not looked into. A pre-check made before this version on a path that is a link watches
  only the file the link led to then: make it again with `--force`.
- `--kind hours --between 08:00-18:00 [--tz Europe/Paris]`: wakes only between those times.

When in doubt it wakes: the first run (for `command` and `files`), a failure, a timeout, too many files, an unknown zone.
`FILE.state` beside it keeps a fingerprint and a time, never the output or a file name. The file itself
holds the command and the paths you gave; only you can read it (a wrapper written by `wrap` too). These
three cover one case: nothing changed, so there is nothing to say. A job whose reason to speak
is the model's own judgment (is this worth telling?) cannot be pre-checked this way. Run the
file in shadow first (above). Not shown on a real harness yet.

## Counting a second agent: Claude Code (early)

The counter can also read the sessions Claude Code stores, instead of the Hermes database. Same
counting, same files in the counter's folder, same receipt. Read this section before the first run.
On this folder pass `--agent claude-code` to the receipt too: it then counts the lessons of that label.

**What it reads.** Claude Code keeps one folder a project (under `~/.claude/projects/` on a default
setup), with one file a session. The counter reads only the folders you name with `--projects`, only the
session files directly inside them, read-only. There is no default folder.

**Start with the counts. This makes no model call and sends nothing anywhere:**

```sh
PYTHONPATH=/full/path/to/satis-lesson-check /full/path/to/python3.12 -m satis_counter \
  --dir /full/path/to/cc-counter --reader claude-code --agent claude-code \
  --projects /full/path/to/one/project/folder --count-only
```

Which folder is which project: Claude Code names each folder after the project's full path, with
every character that is not a letter, a digit or a dash (slashes, dots, spaces, underscores, `@`)
turned into a dash (a project in `/srv/code/my_shop.v2` is the folder `-srv-code-my-shop-v2`; a
double dash is normal), so `ls ~/.claude/projects` shows them by name.

It labels the sessions, prints how many sessions, events and characters it would read, how many
sessions it left out and why, and how large the next ask would be. The same command without
`--count-only` is the nightly run (it asks through the `claude` command, as for Hermes; schedule it
the same way). Use a counter folder of its own for each agent, and give `--agent claude-code` so the
lessons carry that label in your lesson file. (Here `--agent` takes the label alone; on the page for
several agents below it takes `LABEL=FOLDER`.)

**Four things to know before you trust a number:**

- **The layout of these session files is not documented by their vendor** and can change with any
  release of Claude Code. We read it from third-party descriptions and from one real folder (counts
  only). A line that cannot be read as JSON is left out and counted as "not readable"; a line of a
  kind the counter has no use for (the program's own bookkeeping) is counted under "other kinds",
  never guessed at. "Other kinds" is normally large (more than half the lines on the folder we
  counted) and is no fault. **Stop and tell us if "not readable" is above 0, or if the events fall
  to nearly nothing after an update of Claude Code.**
- **"A person's session" means only "not started through the SDK".** A session a script started
  (`claude -p`, the SDK) is marked in its file, and the counter leaves it out, because its first
  message is a brief and not something you said; the run says how many it left out.
  `--include-scripted` reads them too. A session that another program opened in the desktop app is
  not marked, and counts as yours; so does `claude -p` run by anything the desktop app started (the
  app puts its own mark on every process under it; seen on one machine). If programs drive your Claude Code, the corrections found may not
  be a person's.
- **A run nobody watched has no corrections to count.** The counter looks for what a person told
  the agent; in a session where the only thing you typed is the first request, it finds nothing,
  by design. Lines the program itself puts where your messages go (the word that a background
  command ended, a reminder, a command's output, the mark of an interruption) are passed over
  when the whole message is one or more of them and nothing else, so they are not read as you
  speaking; a sentence of yours beside or between them is kept whole. On three real folders
  (counts only) 156 messages were wholly such a line and 5 of them carried the program's own
  mark, so the mark alone would not find them. The list is not complete: the lines a slash
  command leaves are still read as yours.
- **Helper agents' spend is left out unless you ask.** Sub-agents a session started keep their own
  files beside it. They are never read for text, and the cost (below) does not open them by default:
  it is then too low, and the receipt says by how many files.
- **A pattern reads every folder it matches.** `--projects` takes names or quoted patterns, and a
  pattern is matched again on every run. `'/.../projects/*'` is every project you have, including
  ones you may not want read or sent to a model, and every project you start later. Name folders one
  by one unless you mean that.

Claude Code removes old session files (after 30 days unless you set otherwise), so a counter run less
often than that misses sessions.

**What Claude Code cost.** As for Hermes, a separate command with no model call; it takes token counts,
the model's name and the day from the same folders, never text:

```sh
PYTHONPATH=/full/path/to/satis-lesson-check /full/path/to/python3.12 -m satis_counter.cost \
  --dir /full/path/to/cc-counter --reader claude-code --projects /full/path/to/one/project/folder
```

The classes are "session" (your sessions), "scripted" (sessions a script started: the cost keeps them,
the counter does not) and "sub-agent". `--helper-usage` also opens the helper agents' own files, for
the token counts only. These files hold no result for a run, so the receipt has no "ended with
nothing" line for Claude Code.

| Option | Command | What it does |
|---|---|---|
| `--reader claude-code` | counter, cost | read Claude Code's session files instead of the Hermes database; needs `--projects` |
| `--projects FOLDER ...` | counter, cost | the project folders to read, by name or quoted pattern; none by default |
| `--count-only` | counter | label, import, count and print; no model call |
| `--include-scripted` | counter | also read sessions a script started (left out by default) |
| `--helper-usage` | cost | also take token counts from helper agents' own files (not opened by default) |

### Where the tokens went in Claude Code (early)

The page "Where the tokens went" also reads Claude Code's session files (no model call, no prices,
nothing written):

```sh
PYTHONPATH=/full/path/to/satis-lesson-check /full/path/to/python3.12 -m satis_counter.where \
  --reader claude-code --projects /full/path/to/one/project/folder [--days 14] [--to DAY]
```

`--projects` takes project folders: Claude Code keeps one for each project, all of them in one
projects folder. For all of them at once, give that folder with `/*` after it, in quotes
(`--projects '<your Claude Code projects folder>/*'`). Given the projects folder itself, it reads
nothing and says in one line how many project folders it holds (exit 2).

It reads token counts only, from the folders you name (none by default), read-only; helper agents'
own files only with `--helper-usage`. An answer stored in two files (a resumed session) is one call, on the
day of the earliest time stored for it, with the counts of its last copy. The page prints the tokens in the days and a day, the split by
kind (fresh input, written to cache, read from cache, output) with what the cache reads are of the
tokens and of their cost weighed by list price (a cache write counts 1.25, and 2 for the part the file says is
kept for an hour), by model, sub-agents against the main thread, the largest projects and sessions, the days with the most tokens, and up to four counts
worth a look: a session whose cache was rebuilt 5 or more times; sub-agents at 30% or more of all
tokens; one session at 25% or more (with 2 sessions or more); calls on a context above 100,000 tokens
at 50% or more of the main thread's prompt cost (a long context is read again at every call; the page
counts it and does not say what a shorter one would save). "Cache rebuilt" is a call that wrote more to the cache
than it read from it: the prompt paid again in full. Projects and sessions are short hashes of their
names; `--with-text` prints the folder's name and the session's id instead. `--all` adds every project,
the 20 largest sessions, every day and the rules.

Not shown on a real Claude Code folder yet.

### One page for several agents

With a counter folder for each agent, one command prints a line an agent (no model call, nothing
written; counts, dates and your labels only):

```sh
PYTHONPATH=/full/path/to/satis-lesson-check /full/path/to/python3.12 -m satis_counter.agents \
  --agent hermes=/full/path/to/agent-counter --agent claude-code=/full/path/to/cc-counter \
  --lessons-file /full/path/to/lessons.jsonl
```

Each agent's numbers are exactly its own weekly receipt's, with how it was counted. A total adds only
lines counted the same way. It prints no number for a lesson learned on one agent and said again on
another: each counter reads one agent's record and knows only that agent's lessons, so such a repeat
is written down as a new lesson (see "The same lesson on two agents" in
[`lesson-format.md`](lesson-format.md)). Other options: `--check-log LABEL=FILE` (that agent's check
log), `--prices FILE`, `--until`, `--days`, `--json`.

This part is the least tried: one real folder, counts only, and no full night on anyone's real
Claude Code sessions yet.

### If you also use Claude Code: giving it your lessons (early)

The folder holds two hook commands for Claude Code, `python3.12 -m satis_claude_code session-start` and
`pre-tool`. The first places your kept lessons at the start of each session, from the same lesson
file; the second gives a planned tool call a second look, watch-only by default. Settings to paste,
what they do not do, and what has been tried (one real session) are on their own page:
[`claude-code.md`](claude-code.md). The Hermes plugin is not changed by them.

The same two hooks can be installed as a Claude Code plugin, watch-only, without editing a settings
file: three commands (add this repository as a marketplace, install `satis-lessons@satis`, set the
path of your lesson file). **Installed once so far, in a scratch project. The paths you set are kept
in your user settings, not in the project;** the commands, what is written where and what removal
leaves behind are on the same page, under "Install as a plugin".

### What you wrote about yourself (early)

A second file you own, beside the lesson file: one sentence an entry, a preference or a fact
(`satis-about/1`; contract and commands: [`about-format.md`](about-format.md)). Only you add entries
(`python3.12 -m satis_lessons.about add FILE "I like short answers."`); no review and no agent writes
there. **Today only the Claude Code hook places it** (`session-start --about-file`). The Hermes
plugin does not: on Hermes you paste the output of `python3.12 -m satis_lessons.about block FILE`
yourself. The file goes into an agent's instructions and so to its model provider; the page lists
what must never be in it.

The weekly receipt counts it when given the file (`--about-file FILE`, and `--starts-log FILE` for
the hook's `starts.jsonl`): entries kept, how many you have not confirmed in 90 days, at how many
session starts the agent was given entries, and how many of your preferences you still had to say.
It never says an entry was followed: given, and what you had to say anyway, is all that can be
counted. The receipt's days end yesterday, and it needs a counter folder with a finished night. For
today's session starts, or if Claude Code is the only agent you use,
`python3.12 -m satis_lessons.about summary FILE --starts /your/folder/claude-code-check/starts.jsonl`
prints the same lines for the 7 days ending today, with no counter at all.
