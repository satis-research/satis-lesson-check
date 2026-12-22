# Updating the Satis lesson check

Your data stays where it is: the counter's folder, your lesson file, both logs and your settings
are outside everything an update replaces. The short form is on the [front page](README.md#updating-it).

## This folder (the counter, `review`, the receipt)

`git pull` in your clone (or download it again). The counter and `review` run from this folder, so
they are new from the next run; a cron line that names this folder needs no change.
Since 0.1.11 the folder also has [Where the tokens went](counter.md#where-the-tokens-went), a page
that needs no plugin: `python3.12 -m satis_counter.where --home ~/.hermes`.

## The Hermes plugin

It is a copy. Move the installed folder out of `plugins/` (to the trash, or to a folder of your
own outside it), then copy the new one from this folder, then restart the agent:

```sh
mv <hermes home>/plugins/satis_lesson_check ~/.Trash/satis_lesson_check.$(date +%Y%m%d-%H%M%S)
cp -R satis_lesson_check <hermes home>/plugins/satis_lesson_check
```

(`~/.Trash` is the macOS trash; on Linux, any folder outside `plugins/`. The name carries the
time, so a second home's old copy does not land inside the first's.) **Never leave the old
copy beside the new one inside `plugins/`, even renamed:** Hermes reads every folder there, both
carry the same name in their `plugin.yaml`, and the one later in sort order wins, so
`satis_lesson_check.old` would be the one loaded.

To restart: `hermes gateway restart`. It refuses while the agent
is in live work. Wait for a quiet moment. Adding `-y` restarts it anyway and interrupts that work,
so use it only if you accept that. A gateway you started yourself in a terminal (`hermes gateway
run`) is not restarted by that command: stop it there and start it again. After the restart,
`hermes gateway status` should show your platforms connected again.
`hermes chat` starts a gateway for its home that exits when idle; until it exits, it keeps the old
plugin and the old settings.

Copying over the old folder would leave behind files a newer version deleted, and the old
`__pycache__`. Nothing of yours is in that folder: the settings are in the profile's `config.yaml`,
the log is in `<hermes home>/plugin-data/satis_lesson_check/`, and the lesson file is where you put
it. (If you pointed `log_file` or `lessons_file` into the plugin folder yourself, move that file out
first.) The copy's `plugin.yaml` says what is installed (now `version: "0.1.18"`).

What changed, newest first:

- **From before 0.1.18** (the Hermes plugin; the Claude Code plugin is 0.1.16 with it): a new log of the check or of the
  placed lessons is readable by you only. One that is already there keeps the permissions it has:
  [`check.md`](check.md#settings) and [`place.md`](place.md) have the `chmod` to type once. A pre-check of the
  kind `files` (`satis-shadow starter --kind files`) written before this version should be made again with `--force`: it can skip a
  run when a link it watches is moved, when a file it watches was gone and is back, or when another file of the same size and time took its place. The token page says when its figures may hold older tokens, and weighs an hour-long cache write at 2.
- **From before 0.1.17** (the Hermes plugin; the Claude Code plugin is 0.1.15 with it): a model's
  answer that names no tool in words (such as `{"tool": 42}`) is now `unreadable` and lets the step
  through; before, with `mode: block`, it stopped the step. Two different messages of yours with
  the same time are both read (before, the second was taken for a copy). A row of the check's log
  holds `"asked": true` when the model was asked, so a `timeout` without it ended before that
  ([`check.md`](check.md)). A counted lesson with no `state` in your lesson file is `proposed`, not
  kept, for the check too ([`lesson-format.md`](lesson-format.md)). In the nightly review, which is not part of the plugin: the caps count
  the fixed instructions sent with `--ask-command`, and a session that started at the same moment
  as the latest one already read is no longer missed.
- **From before 0.1.16** (the Hermes plugin; the Claude Code plugin is 0.1.14 with it): nothing
  changes in what the plugin does. The version marks the release in which the token page and
  `saved` weigh a cache read by its model's own list-price ratio where the provider's price page
  lists one (0.025 or 0.05; 0.1 for any other model), so a cost share can differ from the one an
  earlier folder printed ([`counter.md`](counter.md#where-the-tokens-went)). `saved note` now
  writes `"weights": 2` on its line; `saved` says once under a job when its note's forecast was
  weighed by the earlier rule. Lines already in your changes file are not changed.
- **From before 0.1.15** (the Hermes plugin; the Claude Code plugin is 0.1.13 because it shares
  the same lesson code): `dry_run.py` exits 0 whenever it prints its report (CHECKED, `gate_skip`
  or `no_lessons`), and 2 when the lesson file is missing, cannot be read or is not
  `satis-lessons/1` (before: 1 for `no_lessons`, `gate_skip` and an unreadable file; see
  [`check.md`](check.md)). A newly counted lesson whose text is exactly that of one still
  proposed is no longer added again: the earlier one counts it in a new field, `proposed_again`,
  and the review shows "proposed N times" ([`lesson-format.md`](lesson-format.md)). Lines already
  in your lesson file are not changed.
- **From before 0.1.14** (the Hermes plugin; the Claude Code plugin is 0.1.12 because it shares
  the same code, and nothing changes in what it does): only with `place_hold_out` on. Which
  sessions are held out is now drawn from the first byte of the session id's SHA-256 (at `0.5`,
  odd is held out), so a different half of sessions is held out than in 0.1.13; every
  `starts.jsonl` row names the session's `platform`; a held-out or skipped session's row carries
  `chars` 0, and a skipped session's row its `arm` ([`place.md`](place.md#holding-some-sessions-out)).
- **From before 0.1.13** (the Hermes plugin; the Claude Code plugin is 0.1.10 because it shares
  the same code, and nothing changes in what it does): two new settings for placing the lessons,
  both off by default, so nothing changes unless you set one. `place_hold_out` leaves the lessons
  out of a share of new sessions, for a comparison; `place_where: with_person` places them only in
  sessions that are not on the platforms in `place_skip_platforms` (default `cron`)
  ([`place.md`](place.md#holding-some-sessions-out)).
- **New in this folder, no new plugin version:** `saved`: what a change to a scheduled job saved;
  `saved note` records a cut by the id the token page printed
  ([`counter.md`](counter.md#what-a-change-to-a-scheduled-job-saved-early)).
- **From before 0.1.12:** nothing changes in what the plugin does. The folder around it changed:
  the lesson file's commands gained `export` and `import-text`
  ([`lesson-format.md`](lesson-format.md#taking-lessons-out-and-bringing-text-in)), and three
  statements on the token pages and the pre-check starter were corrected.
- **From before 0.1.11:** the check makes at most 40 model calls a day by default, not 200
  (`max_checks_per_day`, [`check.md`](check.md#settings)). On the first real agent the check ran
  far below 40 a day, and a smaller ceiling bounds the cost of a fault. A `max_checks_per_day` you
  set yourself in `config.yaml` still wins. The check's log and the place log now hold the ids of
  the lessons (never their text).
- **From before 0.1.10** (0.1.9 was never published, so its changes are here too):
  - **The check works on a gateway that serves several profiles.** On one
    (`gateway.multiplex_profiles: true`), earlier versions failed every check with
    `UnscopedSecretError` (log rows `model_error`): the check's model call ran where Hermes could not
    tell which profile's credentials to use. A home with one profile did not show it. The fix has a
    unit test and has not yet been run on such a gateway
    ([`check.md`](check.md#when-the-log-shows-model_error)). After 3 `model_error` rows in a row,
    one warning line now goes to Hermes's own log, with the error's class name only.
  - A new setting, `place`, off unless you switch it on: each new session is given the lessons
    you kept, as one section of the system prompt ([`place.md`](place.md)). Nothing changes for
    the check, and nothing is placed until you set `place: "on"` and restart.
  - With it, `place_sections: 2` adds a second section for the kept lessons the first has no room
    for ([`place.md`](place.md#when-not-every-kept-lesson-fits)); it is 1 unless you set it. The
    dry run says how many sections your file needs.
  - Fixes to `place` before its first release: a session keeps its last good block when the
    lesson file cannot be read later; comment marks inside a lesson are broken so Hermes's wrapper
    around the section stays whole; a counter's lesson with no `state` is not placed.
- **From before 0.1.8:** the check carried the 12 lessons most recently said whatever their kind,
  so in a file with many lessons about replies the lessons about tool calls could be pushed out
  and the check never ran. Now lessons about tool calls take the places first. Run the dry run
  (front page, "The check before a tool call", step 2) to see what yours carries.
- **From before 0.1.6:** there is now a limit of 200 checks a day ([`check.md`](check.md#settings)).
- **From before 0.1.3:** only lessons you kept are read, so `review` your file once (the counter
  prints the line) or the check has nothing to use.

## The Claude Code plugin

```sh
claude plugin marketplace update satis
claude plugin update satis-lessons@satis --scope local
```

Then start a new session. If the second command says "already at the latest version" and
`claude plugin list` shows less than 0.1.9, uninstall and install again, then run the install's
`claude plugin configure` line again (the third of the three commands near the top of the front
page, also in [`claude-code.md`](claude-code.md#install-as-a-plugin-the-short-way-watch-only)): the
install asks for nothing and only prints that the options are not set.

Tried by us only from a local marketplace folder (0.1.2 to 0.1.3, 2026-12-14: the update worked and
the lesson-file setting survived); not yet from the marketplace as hosted on GitHub.

- **From before 0.1.16:** the hooks' own log and state files are never written through a link of their name; what the hooks
  answer is as before. It comes with the Hermes plugin's 0.1.18.
- **From before 0.1.15:** an answer of your `--ask-command` that names no tool in words is
  `unreadable` and lets the step through (before, in block mode, it stopped the step), and a row of
  the log holds `"asked": true` when the command was run. A counted lesson with no `state` is not
  given to a session. It comes with the Hermes plugin's 0.1.17.
- **From before 0.1.14:** nothing changes in what the Claude Code hooks do; the version follows
  the Hermes plugin's 0.1.16 (the token page's cost shares weigh a cache read by its model).
- **From before 0.1.13:** nothing changes in what the Claude Code hooks do; the version follows
  the Hermes plugin's 0.1.15, whose lesson code it shares (a lesson counted again with the same
  text is merged into the one still proposed, with a `proposed_again` count).
- **From before 0.1.12:** nothing changes in what the Claude Code hooks do; the version follows
  the Hermes plugin's 0.1.14, whose code it shares.
- **From before 0.1.11:** when the session-start hook cannot read your lesson file, its one line
  now names the file and prints a `check` command for it that runs as printed from any folder
  (before, it said `python -m satis_lessons check FILE`, which stock macOS cannot run). Nothing
  else changes in what the Claude Code hooks do.
- **From before 0.1.9:** a label that ends in a line break is no longer taken as a label (the
  lesson file's package); nothing changes in what the Claude Code hooks do.
- **From before 0.1.8:** the lesson file's own commands gained `export` and `import-text`
  ([`lesson-format.md`](lesson-format.md#taking-lessons-out-and-bringing-text-in)); nothing changes
  in what the Claude Code hooks do.
- **From before 0.1.7:** a file it shares with the Hermes plugin (`core.py`) changed with the
  Hermes check's new daily limit. The hooks' log now holds the ids of the lessons (never their
  text); nothing else changes in what the Claude Code hooks do.
- **From before 0.1.6:** a file it shares with the Hermes plugin (`core.py`) changed with the
  Hermes side's fix for gateways that serve several profiles; nothing changes in what the Claude
  Code hooks do.
- **From before 0.1.5:** when 3 or more lessons wait for your yes (or one was proposed over 14
  days ago), the session-start block ends with one sentence asking the agent to run
  `review FILE --sheet` and ask you once, at most once in 7 days when the hook has `--dir`
  ([`claude-code.md`](claude-code.md)). A file it shares with the Hermes plugin also changed
  (the Hermes side's new `place` setting).
- **From before 0.1.4:** its tool-call note reads the lessons in the same order as the Hermes
  check, lessons about tool calls first.
