# What the add-on cost on one agent, and why it claims no saving yet

One Hermes agent, our own, 18 days (2026-12-02 to 2026-12-19); the add-on was on for the last
6 (2026-12-14 to 2026-12-19). One agent and one person: this is a record, not a study. No
tester's agent is on this page yet; the table at the end is where theirs go.

## 1. Where the agent's tokens went

- 484.4 million billed tokens in 18 days: 61% in 24 long chat sessions, 18% in 79 tasks from a
  task board, 18% in 60 scheduled jobs. Nearly all are cache reads: context sent again with
  every call.
- The agent's use fell about tenfold **before** the add-on came on: 47.3 million tokens a day
  on 12-02 to 12-10, 6.6 million a day on 12-11 to 12-13, 6.5 million a day with the add-on
  on. A before/after count would credit the add-on with a fall it did not cause, so we make none.

## 2. What the add-on itself used

| part | tokens a day | share of the agent's | how known |
|---|---|---|---|
| lessons placed in the prompt (sent again with every call) | 0.15 to 0.31 million | 2.3% to 4.7% (about 1.5% to 2.2% of the cost, weighted by list price) | estimate |
| the check before a tool call (29 model calls a day) | 50,471 | 0.78% | measured |
| the nightly review (1.5 calls a day) | 6,548 | 0.10% | measured |
| **all** | **0.21 to 0.36 million** | **3.2% to 5.6%** | |

Weighted by list price means each token counts by its list-price ratio to a fresh input token
(cache read 0.1, cache write 1.25, output 5): a share of cost, not a bill. The figures here were
weighed so. The token page's cost shares now weigh a cache read by its model's own ratio where the
provider's price page (https://platform.claude.com/docs/en/about-claude/pricing, read 2026-12-21)
lists one (0.025 or 0.05, on the models named in `satis_counter/weights.py`); a model not in that
list is weighed at 0.1. Only the lessons are priced so far; the other rows are tokens.

Tool calls waited 78 seconds a day in all for the check. We had expected under 2%. It is more,
because a block of lessons in the system prompt is paid again at every call.

## 3. What it saved: nothing we can measure yet

- The check ran in watch-only mode, so it changed nothing the agent did.
- The lessons were placed in every session they could reach, so there is no session without
  them to compare with. Seven scheduled jobs ran often enough on both sides: 3 went down,
  4 went up (median +2%). No difference is claimed.
- The person hardly spoke to the agent in those 6 days, so corrections cannot show it either.
- 25 changes were made to scheduled jobs in this record. None was proposed by the add-on.
- The first three cuts the token page offered on this agent (2026-12-21) were all wrong. One job was about to end, so
  there was nothing left to save. One was useful: it had something to say in 5 of its last 10 runs. One kept a ledger
  in silence: the page forecast 346,000 tokens a day, and a replay of the pre-check over 14 days skipped 0 of 14 runs.
  Since then a cut is offered only with a replay, and the page offers no pre-check here.

## 4. What we changed because of it

- The lessons can now be left out of a random half of new sessions, each one logged. With that,
  two weeks of ordinary jobs give a measured difference against sessions without them.
- The lessons can now be placed only where they can matter (sessions with a person present),
  which removes most of the cost in section 2.

Both are settings in the add-on, off by default ([place.md](place.md)). On this agent: not yet
switched on.

Most of this agent's tokens were in long chats that read their whole context again at every
call. The token page shows that split (the "you typing" column) but does not yet name it as a
cut: we are counting first whether the same holds on a second kind of agent.

## 5. What this does not show

- That the add-on saves nothing: this installation could not show a saving if there was one.
- Money. Tokens only; the agent ran on a subscription, so these tokens had no price per token.
- Anything about a second agent. Yours would be among the first.

## 6. Testers' weeks

Each row is one tester's week, from their `saved` page as printed, added with their yes. A
before/after count on one agent is not an experiment: other changes in the same days show up in
it too, as section 1 shows.

| agent | cut | forecast a day | measured median a day | days after | below every day before | the add-on's own use | did the job still do its work |
|---|---|---|---|---|---|---|---|
| (none yet) | | | | | | | |
