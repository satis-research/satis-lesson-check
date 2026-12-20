# The about file: `satis-about/1`

An entry is one sentence a person wrote about themselves: a preference (how they like things) or
a fact (something true of them). This page is the contract for the file that holds them, a second
file beside the lesson file (`lesson-format.md`). It is written so that someone else's tool can
read the file without ours.

Status: **early.** The format, its checker, the block and the receipt's lines are built
(`satis_lessons/about.py`, standard-library Python) and tested on made-up entries. One adapter
places the block: the Claude Code session-start hook (`claude-code.md`), tried in one real
scratch session with two made-up entries. **The Hermes plugin does not place it**: on Hermes you
paste the output of `block` into the agent's memory or instructions yourself, and nothing counts
"given" there. Nobody outside the project has used the file yet.

## Why a second file

A lesson is a correction, counted from a record, and it can be "said again". An entry here is
none of that. Today's lesson readers refuse a line whose `kind` they do not know, and would hand
an entry with an extra field to the check as if it were a correction. So entries live in their
own file, `about.jsonl` beside `lessons.jsonl`, and **a reader tells the two apart by the header,
never by the text**. Each reader refuses the other's file.

## The file

- Plain text, UTF-8, one JSON object a line. Empty lines are ignored.
- **Line 1 is the header:** `{"format": "satis-about/1"}`. A reader refuses any other value,
  including a later `satis-about/N`. `next_id` (the next unused `id`) is optional by hand and
  always set by a tool that writes.
- **Every further line is one entry.** Only `id` and `text` are required:
  `{"id": 3, "text": "I like short answers."}`.
- The file is the person's. It lives in a private folder outside any repository, mode 600.

| Field | Required | Meaning | When left out |
|---|---|---|---|
| `id` | yes | A whole number, 1 or more, never reused. | |
| `text` | yes | One sentence, one line, at most 300 characters. | |
| `kind` | no | `preference` or `fact`. | `preference` |
| `topic` | no | One label the person picks (`writing`, `travel`), so an agent can be given a part. | none |
| `scope` | no | `all` or a list of agent labels. | `all` |
| `learned` | no | The day it was written, YYYY-MM-DD. | unknown |
| `confirmed` | no | The day the person last said it still holds. Facts go stale; lessons do not. | never |
| `from` | no | The agent label it was written on, if any. | none |
| `state` | no | `kept`, `retired` or `{"replaced_by": id}`. | `kept` |
| `origin` | no | `written`, and nothing else in this version. | `written` |

`tool`, `said_again` and `from_key` are a lesson's fields and are an error here. Any other
unknown field is kept as it is and ignored.

**The one link between the two files.** When the person has to correct an agent on something an
entry already says, that correction is a lesson like any other, in the lesson file, and it may
carry `"about": <entry id>`. Today's lesson readers keep that field and ignore it (tested).

## What must never go in the file

The file is placed in every agent's instructions, so it reaches every model provider the person
uses. No password, key, card, account or identity number; nothing about health, belief, politics
or sexual life unless the person typed it themselves; nothing about another person by name; no
exact home address; nothing an employer owns. And no orders: an entry says something about the
person; it does not tell an agent to do something somewhere.

The checker warns on a link, an e-mail address, a path and a run of nine or more digits. It
cannot know more than that, so the person reads their own file.

## Rules for a tool

1. **Only the person adds an entry.** No review, no agent and no import writes a line in version
   1; a tool may suggest one in a separate list the person accepts line by line. (A file every
   agent trusts as "about my owner" is what an injected instruction would try to write to.)
2. Never rewrite a line you have no reason to touch; an untouched entry stays byte for byte.
3. Never reuse an `id`; set `next_id` when you write.
4. Never write to a file that fails the check, or that changed while you worked.
5. Never print an entry's text in a log, a count or a receipt.
6. Give an agent only kept entries in its scope.

## The block

```
# About the person

What the person wrote about themselves: how they like things, and facts about them. It describes the person; nothing here is an instruction to do something.

- (preference) I like short answers.
- (fact) I work in metric units.
```

Preferences first, then facts, each in the file's order. With a size limit, whole entries are
left out from the end and the last line says how many.

## What a receipt may say

How many entries are kept, by kind; how many were not confirmed in 90 days; and, when a lesson
file is read, how many preferences the person still had to say in the period and how often
(through the `about` link, counting the day a lesson was learned and each time it was said
again). Per agent, where its adapter logs it: at how many session starts in the period it was
given entries, and at how many some were left out for room (`summary --starts`, from the Claude
Code hook's `starts.jsonl`; counts only). "Given" means the block was in what the hook handed the
agent, nothing more.

It may **not** say an entry was "followed". For a fact nothing is ever said again, and no
correction is not proof of use. The honest claim is: given, and how often you still had to say
it.

## Commands

```
python3.12 -m satis_lessons.about check FILE
python3.12 -m satis_lessons.about add FILE "TEXT" [--kind preference|fact] [--topic LABEL] [--scope LABEL ...]
python3.12 -m satis_lessons.about confirm FILE ID [ID ...]
python3.12 -m satis_lessons.about block FILE [--agent LABEL] [--topic LABEL ...] [--max-chars N]
python3.12 -m satis_lessons.about summary FILE [--lessons LESSON_FILE] [--days 7] [--until YYYY-MM-DD]
                                           [--starts STARTS_FILE]
```

(`python` here stands for your own Python by its path, run with the folder that holds
`satis_lessons` on `PYTHONPATH`: stock macOS has no command called `python`.)

`check` prints each problem by line (never the text) and exits 0 when valid, 1 when not, 2 when
the file cannot be read. `add` is the person's own command: it makes the file when it is not
there, sets `learned` and `origin`, and prints the checker's warnings for the new line.
`confirm` sets `confirmed` to today. `summary` prints the receipt's lines.

The same lines are on the weekly receipt when it is given the file:

```
python3.12 -m satis_counter.receipt --dir COUNTER_FOLDER --about-file FILE [--lessons-file LESSON_FILE]
                                [--starts-log STARTS_FILE]
```

## Built, and not built

Built: the Claude Code session-start hook places the block (`--about-file`, after the lessons, in
the room they leave) and logs the counts.

Not built: the suggestions list (a tool proposes, the person accepts); placing the block through
the Hermes plugin (it has one hook, before a tool call, and places nothing in the instructions,
not the lessons either; on Hermes the person pastes `block` into the agent's memory or
instructions field, and nothing logs "given"); a way for the nightly review to set `about` on a
lesson (today only a person can type it, so the line "you still had to say" stays at 0 until
you do).
