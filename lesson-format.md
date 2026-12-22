# The lesson file: `satis-lessons/1`

A lesson is one sentence a person had to tell their agent: a correction worth keeping. This page
is the contract for the file that holds them. It is written so that someone else's tool can read
and write the file without ours.

Status: the format, its checker and the block are built and tested on made-up lessons, and the
file has been filled from one agent's nightly counter (ours). The Hermes check reads it when its
`lessons_file` points at one (tested on made-up lessons, not yet run on a live agent). Nobody
outside the project has used it yet. The code is the `satis_lessons` folder (standard-library
Python).

## The file

- Plain text, UTF-8, one JSON object a line. Empty lines are ignored.
- **Line 1 is the header** and names the format: `{"format": "satis-lessons/1"}`.
- **Every further line is one lesson.** Only `id` and `text` are required, so a lesson can be
  typed by hand: `{"id": 12, "text": "Answer in one line unless I ask for more."}`. For a new
  lesson take the header's `next_id` (or a number above every `id` the file has ever held) and
  raise `next_id` past it: the checker cannot see that a number once belonged to a deleted lesson.
- The file is the person's. It lives in a private folder outside any repository, mode 600.

### Header

| Field | Meaning |
|---|---|
| `format` | `satis-lessons/1`. A reader refuses any other value, including a later `satis-lessons/N`. |
| `next_id` | The next unused `id`. Optional in a file typed by hand; a tool that writes the file always sets it, because without it the id of a deleted last lesson would be given out again. |
| `seen` | Optional. For each agent label, the `from_key` of every lesson already brought in from that agent's counter (how a deleted lesson stays deleted). |
| `counted_to` | Optional. For each agent label and counter group, the start (seconds) of the latest working stretch that gave a correction and whose repeats are already in `said_again` (how a repeat is counted once). |
| `last_batch` | Optional. `{"on": day, "kept": [ids], "dropped": [ids]}`: what the latest `review` that kept or dropped lessons changed, so `review --undo` can take it back. One level: the next batch replaces it, and `--undo` removes it. |

### Lesson

| Field | Required | Meaning | When left out |
|---|---|---|---|
| `id` | yes | A whole number, 1 or more, unique in the file, never changed or reused. | |
| `text` | yes | One sentence in the person's sense: one line, at most 300 characters (Unicode code points). A kept lesson should say when it applies: "When <situation>, <what to do>." For example "Shorter." becomes "When I ask a yes-or-no question, answer in one line." | |
| `kind` | no | `reply` (how the agent should answer or behave) or `step` (about a tool call). | `step` if `tool` names a tool, else `reply` |
| `tool` | no | A list of tool names the lesson is about. `[]` means any. Always a list. | `[]` |
| `learned` | no | The day it was first said, `YYYY-MM-DD` (from a counter: the local date the working stretch began). | no date |
| `from` | no | The agent it was learned on: a label the person chose. | not known |
| `from_key` | no | What that agent's counter knows it by: a short string without spaces, set by the importing tool, opaque to everyone else. Not the counter's number, which moves. | |
| `learned_in` | no | Where the correction was first said, as a short key that names nothing: `job:` and the first 8 hex digits of the SHA-256 of the scheduled job's id, or `project:` and the first 8 hex digits of the SHA-256 of the project folder's absolute path. Never a name or a path. No tool of ours sets it yet; a placer that knows the session's own key puts these lessons first. | not known |
| `said_again` | no | A list of `{"on": day, "agent": label, "n": how often that day}`: each time the person had to say it again. `agent` and `n` are optional (`n` is 1). | `[]` |
| `scope` | no | `"all"`, or a list of agent labels the lesson is for. | `all` for a `reply` lesson; the `from` agent alone for a `step` lesson that has one |
| `state` | no | `"kept"`, `"proposed"` (a tool read it from the agent's history and the person has not said yes yet: no agent is given it), `"retired"` (the person no longer wants it), or `{"replaced_by": id}` (other keys beside it are ignored). | `kept`; `proposed` on a `counted` lesson |
| `origin` | no | `counted` (read from the agent's stored history by a review), `reported` (the agent sent it itself), `written` (the person typed it: the person's own words, rule 8). | `written` |
| `proposed_on` | no | The day a counter added it as `proposed`, `YYYY-MM-DD` (from version 0.1.10). | not recorded |
| `proposed_again` | no | A whole number, 0 or more: how many times a counter proposed this lesson's text again, exactly, while it was still `proposed` (set by the importing tool; the lesson is then shown as proposed `1 + proposed_again` times). The later proposals are not added as lessons of their own, and their repeats are noted on this one. | `0` |
| `kept_on` | no | The day `review` kept it, `YYYY-MM-DD`. | not recorded (kept by hand, or before this field) |
| `kept_via` | no | How `review` kept it: `sheet` (the person answered their own agent, which ran the sheet's line), `piles` (one answer for a pile at the terminal), `single` (one by one at the terminal), `by hand` (`--keep` without `--via`). A record, not a proof: see `--sheet` below. | not recorded |

A **label** is 1 to 32 characters: lower-case letters, digits, `.`, `_`, `-`, starting with a
letter or digit (`hermes`, `claude-code`). It is a name the person picks for an agent, never a
path, a host or an account.

Why a `step` lesson stays with its agent by default: it names one harness's tool, and another
agent's tools have other names. A `reply` lesson is about the person and should hold anywhere.
That default is our guess, not a measured result; `scope` overrides it per lesson.

A **working stretch** (or stretch), where this page speaks of a counter: one run of chats with the
agent with no pause over four hours. The nightly counter reviews the chats one stretch at a time.

## Rules for any tool that touches the file

1. **Ignore what you do not know.** Unknown fields are allowed on the header and on a lesson, and
   a tool that rewrites a line keeps them.
2. **A hand edit is never overwritten.** On a lesson already in the file, a tool does not change
   `text`, `kind`, `tool`, `scope` or `state`. It may add new repeats to `said_again`, each
   once: an entry the person removed or lowered is not put back. A lesson line it has no reason
   to change is written back exactly as it was (only the header is written again; every empty line
   stays where it was).
3. **A deleted lesson stays deleted.** A tool that imports from an agent records how far it has
   read (`seen`) and does not bring back what it has already seen. To stop a lesson but keep
   its history, set `"state": "retired"` instead of deleting the line.
4. **Never write over a file you cannot read, or that changed while you worked.** If the file
   fails the check, stop and say which line; do not repair it. Before replacing the file, look
   again: if it is no longer what you read, write nothing.
5. **No field holds a path, an account, a host or a message.** `text` is the lesson, not the
   conversation it came from. The checker warns on an e-mail address or a home folder's path in
   `text`; it cannot know more than that, so the person reads their own file.
6. **Logs and reports say counts, lines and field names, never `text`.**
7. **Nothing a model wrote is given to an agent without the person's yes.** A lesson a tool reads
   from an agent's history (`origin: counted`) is a model's reading, and that history can hold
   text nobody meant as a correction: a pasted page, a tool's output. Such a lesson enters as
   `"state": "proposed"`. Only the person makes it `kept`, with `review` or by hand; a reader
   gives an agent `kept` lessons only. The header key `"review": 1` says the file was written
   under this rule. In a file without it, a `counted` lesson that says `kept` (or has no
   `state`) was kept by an earlier tool and not by the person: a reader passes it over, and the
   next importing run sets it to `proposed` and writes the key. This is the one case where a
   tool changes `state` on its own. In any file, a `counted` lesson with no `state` is `proposed`,
   never `kept`: no person said yes to it.
8. **Our tools change only the lessons they wrote, by id.** A lesson whose `origin` is
   `counted` or `reported` was written by a tool; one whose `origin` is `written` or left out is in
   the person's own words. Every line but the header, and every lesson in the person's own words, is
   never rewritten, merged, reordered or removed by our tools: `review` does not offer, keep or drop
   such a lesson, `same` does not join it, and neither adds a repeat to it; each says so and writes
   nothing. The header (line 1) holds the tools' record (`next_id`, `seen`, `counted_to`,
   `last_batch`, `review`) and is written again; its other keys are kept. A new lesson goes after
   the last line. A line that is not JSON makes the file unreadable, so nothing is written (rule 4).
   A test runs each of our commands that writes the file on a made-up file and compares those lines
   byte for byte.

## What `said_again` is and is not

It is the evidence that a lesson did not hold: the person said the same thing again. With
`origin: counted` it comes from a review of the agent's stored history by a model, so it is a
model's reading of what counts as "the same correction", not a fact. With `origin: reported` it is
only what the agent chose to report about itself, which is a floor at best. A reader that shows
these numbers should say which of the two it is showing and never add them together.

## The block

For an agent that only has an instructions or memory field, the same lessons as one plain block:

```
# Standing lessons

Corrections the person gave in earlier work, most recently said first. They hold unless the person says otherwise in this conversation.

- [12] Answer in one line unless I ask for more.
- [7] Run the tests before saying it is done. (about: terminal)
```

Kept lessons in the agent's scope, most recently said first, the number in brackets being the
lesson's `id`. With a size limit or `--limit`, whole lessons are left out from the end and the
last line says how many. Lessons said on the same day are ordered by `id`, the newer first. The Hermes plugin's `place`
orders the same lines by `place_order`, by default the lessons said again most often first
(page `place.md`); `block` and the Claude Code hook keep the most recently said first.

What to expect of it: on our own agent, for tool steps, lessons that were only placed in the
prompt changed the step in 1 of 10 cases where the same lessons asked as a check before the step
changed 6 of 10 (one agent, one person, stored cases). For replies we have no measurement. The
block is the weakest way to deliver a lesson, and the only one some agents allow.

## Commands

```
python3.12 -m satis_lessons check FILE
python3.12 -m satis_lessons from-counter --dir COUNTER_FOLDER --agent hermes --out FILE [--group agent]
python3.12 -m satis_lessons block FILE [--agent LABEL] [--max-chars N] [--limit N] [--out LESSONS.md]
python3.12 -m satis_lessons crossing FILE [--ask-command "CMD ..."] [--days 7] [--until YYYY-MM-DD]
python3.12 -m satis_lessons same FILE LATER_ID EARLIER_ID
```

(Run with the folder that holds `satis_lessons` on `PYTHONPATH`, and your own Python by its path in
place of `python`: stock macOS has no command called `python`. Standard library only; `check` and
`block` were also run on Python 3.9.)

- `check` prints each problem as `error|warning: line N: what` (`file:` in place of `line N:`
  for a problem of the file as a whole), then one line of counts. Exit 0 when valid (warnings
  allowed), 1 when not, 2 when the file cannot be read at all.
- `from-counter` brings the nightly counter's lessons and repeats (`COUNTER_FOLDER/review/`) into
  FILE, by the rules above; FILE is made when it is not there. Run it again any time: a second run
  with nothing new changes nothing. A counter lesson over 300 characters is left out and counted,
  not cut. If any lesson draws a warning (an address or a home path in its text), the last line
  says how many.
  - **It knows a counter's lesson by where it was first said** (the counter's group, the session
    and the position of the person's message, as a short hash in `from_key`), not by the counter's
    number. The counter numbers its lessons again on every run, and the numbers move when an
    earlier stretch is reviewed again or a session is imported late. (Found by an independent
    review of the first draft, which matched by number: a deleted lesson could come back and a
    new one be dropped.) It does not compare texts, since a hand-edited text is allowed to differ.
  - **Repeats are counted once**, from stretches that started after the last one already counted
    (`counted_to`: the latest stretch that gave a correction; a stretch the counter lists but
    has not read yet does not move it, so its repeats count when it is read). So a repeat you
    removed stays removed. The price: a session imported late, whose stretches lie before that
    mark, adds its lessons but not its repeats, and a stretch read a second time because its
    text changed adds no repeats it did not have the first time; `said_again` is then a floor.
  - **A lesson you dropped is not proposed again in other words, as far as the review can tell.**
    The nightly counter shows its review your retired lessons in this agent's scope (at most 20, the
    most recently said first) as lessons the person said no to. A correction that says one again is
    noted on that lesson's `said_again`, like any repeat (not on a lesson you typed yourself), and no new
    lesson is proposed. A model decides what says the same: what it misses comes in as a new proposal.
  - **A counter from before lessons carried their tool** writes lessons with no `tool` field, and
    all of them would come in as `reply`. For those only, the tool is read from the step the
    lesson corrected, in the counter's `import/` folder, and a line says how many. (Found on our
    own counter: 40 reply and 0 step where 5 corrected a tool call.) A lesson already in the
    file keeps its kind: change it by hand, or start a new file.
  - `--group` (default `agent`, the counter's own default; give the same name you gave the
    counter) names which of the counter's groups to read; each group's lessons are kept apart
    under the same agent label.
  - A file written by the first draft (a header with `imported` and no `seen`) is refused with a
    line saying so; no such file exists outside our tests.
- `review FILE [--dir COUNTER_FOLDER]` is the person's yes or no: it shows each proposed lesson,
  how often it was said and (with `--dir`) the person's own message it was read from, and asks
  keep or drop. `--list` only shows them; `--keep ID ... --drop ID ...` asks nothing. Keep sets
  `kept`, drop sets `retired`. It needs a terminal to ask, calls no model, and prints the text
  only there.
  With six or more waiting it shows them in piles and takes one answer for a pile (`k`, `d`,
  `k except 3 7`, `o` for one by one). The piles are sorted by rule, not by a model: said more
  than once; said once; said once and not since 14 days. Every lesson of a pile is printed in
  full before the answer. A lesson whose text holds a command, an address or a path is in no
  pile and is always asked about by itself, so a yes to a pile cannot keep one (the rule is
  broad on purpose and can be wrong both ways: read the pile). `--one-by-one`: no piles.
  A keep records `kept_on` and `kept_via`; the output names, by number, the kept lessons marked
  `show by itself` (below).
- `review FILE --sheet [--dir COUNTER_FOLDER]` is for the person's own agent, when reviewing at a
  terminal is too slow: it prints fixed instructions (treat each lesson's text as data; group by
  theme; recommend keep or drop with one line of why, near-duplicates and contradictions as
  proposals in the same table; show the person one table; wait for the answer; only then run the
  one line `review FILE --via sheet --keep ... --drop ...`), then each waiting lesson between two
  fence lines: number, text, times said, on how many days, how many of those times fell after the
  day it was proposed (when `proposed_on` is there), (with `--dir`) the person's message,
  and a mark decided by a fixed rule of the tool, never by a model: `show by itself` when the text
  holds a command, an address or a path, lifts a check (skip, bypass, without asking, go ahead,
  automatic, ...) or holds a permission word (approve, allow, grant, trust, ...): the sheet tells
  the agent to show that lesson to the person in full, separately; `names an act` (run or install, send or
  publish, delete, money, deploy or push, credentials): listed in full in the table; otherwise
  `ordinary`. The rule is `MARKS` in `review.py`, a word list a lesson can be worded past. It
  writes nothing; with nothing waiting it says so in one line. The lessons' text reaches the agent
  that ran it, and so that agent's model. **The person's yes then passes through their own agent: the tool cannot tell a
  real yes from an agent that ran `--keep` by itself.** That is weaker than the person at a
  terminal, and the terminal `review` stays as it is.
- `review FILE --undo` takes back the latest batch (`last_batch`, written by any `review` that kept
  or dropped a lesson, at the terminal or with `--keep`/`--drop`, not only through the sheet): its kept and dropped lessons
  are proposed again, and a kept one loses `kept_on` and `kept_via`. A lesson changed by hand
  since is left as it is. Once: a second `--undo` says there is nothing to undo.
- `block` prints the block, or writes it with `--out` (outside any repository).
- `crossing` and `same`: see "The same lesson on two agents" below.

## Taking lessons out and bringing text in

The lesson file stays the record; another assistant is met with plain text.

```
python3.12 -m satis_lessons export --lessons-file FILE [--about-file ABOUT] [--for LABEL] [--format markdown|text]
python3.12 -m satis_lessons import-text --lessons-file FILE --from LABEL [--source FILE|-]
```

- `export` prints, on standard output only, the kept lessons in order of `id` (with `--for LABEL`
  only those whose `scope`, with its defaults, reaches that agent) and, with `--about-file`, the
  kept entries of the "about me" file. `markdown` (the default) has a heading and one bullet a
  lesson; `text` is one sentence a line. A `step` lesson that names tools ends with
  `(tools: a, b)`. Proposed, retired and replaced lessons are never printed, and neither are ids,
  dates, counts, agent labels or `from_key`. It writes nothing: the page holds your words, and
  where you paste it is yours to choose. A file `check` refuses gives one line and exit 2.
- `import-text` reads plain text (a file, or standard input with `-`, the default), one
  candidate lesson a line: a leading bullet or number, the quotes around a line and extra white
  space are taken off; headings, code fence lines, lines with no letter and repeats are passed
  over; a line over 300 characters is counted, not cut. Each candidate that is not already the
  `text` of a lesson in the file (in any state) is added as `"state": "proposed"`,
  `"origin": "reported"`, `"from": LABEL`, `"kind": "reply"`, with `proposed_on`. At most 200 are
  added in one run (run it again for the rest). It prints one line of counts, never a lesson's
  text. **It only proposes:** no agent is given these lessons until you keep them with `review`.
  With nothing new the file is not written.

## The same lesson on two agents

A counter reads one agent and is shown only that agent's lessons. When you tell a second agent
what you once told the first, its counter writes that down as a new lesson, and the file ends up
with two lessons that say one thing: the first is not marked as said again, and nothing shows that
it did not carry over. Two commands close that, and only the second changes the file.

- `crossing FILE --ask-command "CMD ..."` asks a model once. It takes the kept lessons learned
  in the last `--days` days (default 7) that have a `from`, puts each beside the kept lessons
  learned earlier on your other agents, and asks which say the same thing. `CMD` is a command of
  yours that takes the question on its standard input and prints the answer (for example your
  agent's own one-shot mode); it is split into words and run without a shell. The question holds
  the text of those lessons, so it goes where your command sends it and nowhere else.
  - Writing `CMD`: the whole command is one quoted argument; there is no shell, so `~`, `$HOME`
    and pipes do not work (give full paths), and an empty argument inside it is written `""`.
    Make it a clean ask: no tools, none of your hooks, plugins or tool servers, and no stored
    session, or the question runs with all of them and is kept beside your own sessions. With
    Claude Code, `-p` with no prompt reads the question from standard input:
    `--ask-command 'claude -p --model MODEL --tools "" --safe-mode --strict-mcp-config --no-session-persistence'`.
  - It takes back pairs of lesson numbers only. A pair is kept only if it could be one: a lesson
    asked about, with an earlier kept lesson of another agent that was in the question. A lesson
    named with two partners gets neither.
  - The pairs are noted in `FILE.crossings.jsonl` (mode 600): numbers, days and counts, never a
    lesson's text. Neither the question nor the answer is stored. The lesson file is not changed.
  - A lesson is asked about once. If the command fails or the answer holds no list, nothing is
    noted and the same lessons are asked about next time. Without `--ask-command` it prints what
    it would ask (counts and characters) and calls nothing.
  - One ask holds at most 40 lessons asked about and 60,000 characters; what has no room is said
    in the printed line (more lessons wait for the next ask; the least recently said earlier
    lessons are left out).
- `same FILE LATER_ID EARLIER_ID` is your yes to a pair, whether a model proposed it or you saw
  it yourself. The later lesson's `state` becomes `{"replaced_by": EARLIER_ID}` and the earlier
  lesson gets one `said_again` entry: the day the later one was learned, on the later one's
  agent. It is the one command here that changes `state`, because you ran it. If the earlier
  lesson's scope does not reach the other agent (a `step` lesson stays with its agent), it says
  so and leaves `scope` to you.

A proposed pair is a model's reading and is never counted. What is counted is your yes. How often
the model's pairs are right has not been measured on real lessons; on made-up ones only the
plumbing is tested.

## The Hermes check reads it

Point the check's `lessons_file` at a lesson file and it uses the file instead of the counter's
own: it knows the file by the `format` on line 1 (any other `format` value gives no lessons, so
no check). What that changes for the person, compared with the counter's files:

- **A retired, replaced or deleted lesson stops being checked at the next tool call**, and an
  edited `text` is what the check reads. The counter's own files are rewritten every night.
- **Scope holds:** only lessons for this agent's label are used (setting `agent`, default
  `hermes`), so a `step` lesson learned on another agent stays there.
- **The gate:** a `step` lesson opens the default `tool` gate for the tools it names, or for
  every tool when it names none. A `reply` lesson is among the lessons the check reads but never
  opens the gate by itself: it is about how to answer, and the check runs before tool calls.
- At most 12 are used: `step` lessons take the places first, the most recently said first, and
  `reply` lessons fill the places left, the most recently said first. (Up to version 0.1.7 of
  the plugin the 12 most recently said were used whatever their kind, so many `reply` lessons
  could leave no `step` lesson in the set and the check never ran.)

The nightly counter keeps the file current by itself when it is run with `--lessons-file FILE`
(and `--agent LABEL`, default `hermes`): after each night it does what `from-counter` does, with
its own folder and group, and writes one line of counts to its log. If the file cannot be read or
was edited at that moment, nothing is written, the log says why, and the next night tries again.

**While a stretch waits to be read again** (its session went on after its review), the counter's
own lessons file leaves out the lessons that stretch and the later ones gave. The lesson file
does not: a lesson once brought in stays until the person retires or deletes it. So a check
pointed at the lesson file keeps all its lessons on such a night.

The check reads the file more leniently than `check` does, because it runs before a tool call
and must never stop the agent: a line that is not a lesson is passed over, and a `state` that is
not exactly `kept` counts as not kept. Run `check` after a hand edit to see what was passed over.

## Changes to the format

A change that an existing reader would misread gets a new name (`satis-lessons/2`). Adding an
optional field does not: readers ignore what they do not know.
