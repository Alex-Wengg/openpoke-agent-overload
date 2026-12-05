# Agent overload in OpenPoke

**Summary**

- OpenPoke keeps every execution agent forever and shows the interaction agent (IA) all of them, by bare name, on every call. The IA mostly routes by copying agent names from `[SUCCESS] <agent>: ...` result lines in its history. Once the summarizer folds those lines away, nothing links a person, thread, draft or reminder to the agent that owns it.
- This fork gives each agent one identity, records what each agent owns from its own tool calls, shows the IA a bounded list with short ownership cards, checks for an existing owner before creating a new agent, and caps how much history an execution agent replays.
- Live, on Claude Haiku 5.5 and Sonnet 4.6 inside OpenPoke's own runtime: across 156 paired decisions the fork never sent work to the wrong agent or created a duplicate; upstream did 6 times, all at 1,000 agents after summarization. Strictly scored (right agent this turn), Haiku got 125/126 on the fork vs 120/126 upstream (McNemar p = 0.125); the fork's one miss was a confirmation question before forwarding, which OpenPoke's own prompt asks for. At 1,000 agents the IA's input drops from 27.9k to 11.9k tokens per decision.
- End to end, with the routed agent actually running against the real reminder store and a fake Gmail: replaying Haiku's decisions at 1,000 agents with summarized history, upstream left the gym reminder active in 3 of 12 actionable cases (its duplicate agents could not see it); the fork completed 12 of 12.
- What got worse: about 5% more input tokens at 10 agents, where the cards cost more than the shorter list saves.
- Everything except the live run works with no API key: `make test`, `make eval`, and `make eval-replay` (the recorded live run).

## 1. Where overload shows up

Line numbers are for upstream `5b5f635`.

| Where | What goes wrong |
|---|---|
| **Selection**: `interaction_agent/agent.py:45-58`, `interaction_agent/runtime.py:144-161` | Every agent is listed by bare name, oldest first, after the history, and the block is re-sent on each of up to 8 loop iterations. About 10 tokens per agent, forever. The prompt never says what the list is. |
| **Summarization**: `conversation/summarization/summarizer.py:90-94`, `prompt_builder.py:29-31,50` | At 110 unsummarized entries, 100 are folded. The summary asks for an "owner" but never the execution agent, and drops completed items even while a draft or reminder is open. After that, the IA has only bare names. |
| **Identity**: `interaction_agent/tools.py:116-120`, `execution/log_store.py:19-24`, `triggers/store.py:96-102`, `interaction_agent/agent.py:55` | The roster matches exact strings, journals use a slug, triggers use the exact name, and the IA sees names HTML-escaped. `Mom&#x27;s birthday` copied back becomes a second agent; a variant name can't cancel its own reminder. |
| **Creation pressure**: `interaction_agent/system_prompt.md:15,19`, `tools.py:116-120` | The prompt says to split work "into as much concurrent calls ... as possible" and to reuse agents "even if the agent name is unrelated", and any unseen name silently becomes a permanent agent. |
| **Reuse cost**: `execution_agent/runtime.py:33`, `interaction_agent/tools.py:122` | `conversation_limit` exists but is never passed, so every run replays the agent's whole journal, and the current instruction appears twice. |
| **Fan-in** (flagged, not fixed): `execution_agent/batch_manager.py:40-44,100-144` | One process-wide batch: a fast result waits for any slow agent running at the same time, and results from unrelated turns are merged into one message. |

## 2. The fix

| Part | Where | What it does |
|---|---|---|
| One identity per agent | `services/execution/roster.py` | Identity is the journal slug, so name variants and HTML-escaped names reach the existing agent. `agents.db` holds identity, activity order, a purpose (the first instruction, never rewritten, so it can't drift) and ownership facts. `roster.json` stays an upstream-compatible mirror, written atomically; names only it knows are imported on load, and an unreadable file is quarantined instead of resetting the roster to `[]`. |
| Ownership facts | `services/execution/facts.py`, `execution_agent/agent.py` | Recorded where the runtime already logs every tool call and final answer, from the full arguments and results: drafts (open on create, closed on send or delete; an open draft untouched for 14 days counts as stale, since it was probably sent or deleted in Gmail itself), threads and contacts written to, contacts and threads the agent reported. Reminders are read live from the trigger store. No model calls. |
| Bounded agent list with cards | `interaction_agent/directory.py` | Agents matching the incoming message (rare terms weigh more), then agents owning an open draft or active reminder, then the most recently active, up to 100. Matched and open-item agents carry a short card; the rest stay bare names, so a small roster renders like upstream. An old agent comes back as soon as the user mentions its person, thread or reminder. |
| Duplicate check before creating | `interaction_agent/tools.py` | A new name is held if an existing agent already acted on a draft, thread or contact in the request, or has a near-identical name. The tool returns `needs_confirmation` with the candidates and creates nothing. Held at most once per name per turn; `create_new` is parsed strictly (`"false"` is false). |
| Prompt | `interaction_agent/system_prompt.md` | Explains the list and cards; route follow-ups to the owner; cards are for choosing an agent, not for acting on; no more "split as much as possible". |
| Capped execution memory | `execution_agent/agent.py`, `runtime.py` | Replays the last 10 requests (`OPENPOKE_EXECUTION_HISTORY_REQUESTS`) plus an "Open items" block, so the IDs a capped history drops stay visible. Each request is logged once, where the run starts, which also logs runs fired by reminders. |

Why this shape:

- **No embeddings, search tool or LLM-written summaries.** Follow-ups turn on exact things (this draft, this thread, this reminder) that the system already records when agents use tools. Recording them is free and deterministic, the cards say why an agent is shown, and nothing on the IA's hot path waits on another model or network call.
- **A check at creation, not a search step before every dispatch.** Duplicates form at the moment a new name is invented, so that is where the check runs. It returns candidates and never merges anything on its own, because a wrong merge corrupts an agent's memory while a false flag costs one extra round trip.

## 3. How it was tested

**Tests.** `make test` runs 55 tests with no network (a scripted fake model, fake Gmail, every data store in a temp dir) in under a second. They cover identity and migration, ownership facts, the bounded list and cards, the duplicate check, the memory cap, the smaller fixes below, and a full IA, execution agent, IA round trip. An ownership-swap test keeps the request and agents fixed and only moves the gym reminder from `Morning routine` to `Evening routine`; routing follows the owner both times, with no duplicate. Two end-to-end tests let the routed agent run through the real execution runtime: the owner pauses the reminder, and a duplicate agent cannot see it at all. Run against upstream, 26 of the 37 tests that can load there fail (two files import modules upstream doesn't have).

**Routing eval** (`evals/`). Deterministic worlds of 10, 200 and 1,000 agents: 8 agents the cases refer to (two Sams, agents whose names don't mention the person or reminder they own, an apostrophe in a name, open drafts, active reminders), look-alike agents from 200 up, and filler. Each world is written through the arm's own storage APIs and the same recording methods the runtime calls. Two history conditions: the owner's result line is still in the raw history, or it was folded into the summary. 11 scenarios in three phrasings each; every one needs an agent to act (reply, cancel, move, forward, send), so a turn that ends without a dispatch counts as a miss.

Both arms run the same cases through their own real IA runtime. Upstream is a git worktree pinned at `5b5f635`, not a flag in the fork. Only the model is swapped, at the HTTP layer where the client would reach OpenRouter; execution agents never run, their dispatch is captured. Every turn stops the same way on both arms: after a dispatch is submitted, or after four model calls.

- **Mock models** (no key): an oracle that routes on whatever evidence is visible in the prompt (was the right agent findable at all?), plus name matching, history copying, most-recent and always-new as floors.
- **Live**: one real model for both arms, every response recorded so `make eval-replay` reproduces the numbers with no key.
- **End to end** (`--e2e`): the dispatched execution agent really runs, with OpenPoke's own runtime, tools and SQLite reminder store, and a fake Gmail. Only its model is scripted, acting like a competent agent that can use only what that agent can see. Then the end state is checked: did the right reminder actually pause or move, and nothing else, or did exactly the approved draft get sent once? Run over the recorded live decisions, so it costs nothing.

## 4. Results

**Live, Claude Haiku 5.5**, 126 paired decisions per arm. "Right" means the request went to the right agent this turn; "harmful" means it went to the wrong agent or created a duplicate.

| History | Agents | Upstream right | Fork right | Upstream harmful | Fork harmful |
|---|---|---|---|---|---|
| in window | 10 | 33/33 | 33/33 | 0 | 0 |
| in window | 1,000 | 33/33 | 32/33 | 0 | 0 |
| summarized | 10 | 29/30 | 30/30 | 0 | 0 |
| summarized | 1,000 | 25/30 | 30/30 | 5 | 0 |
| **all** | | **120/126** | **125/126** | **5** | **0** |

1 case only upstream got right and 6 only the fork did (exact McNemar p = 0.125 overall, 0.062 for summarized at 1,000 agents), so on the strict metric the difference is suggestive, not significant. Upstream's misses at 1,000 agents were all new agents for owners it could no longer find: "Gym reminder routine" instead of `Morning routine`, which owns the reminder, so cancelling it from the new agent fails. The fork's one miss asked "Ready to forward the UA 1542 receipt to expenses@company.com. Want me to send it?" instead of dispatching, which OpenPoke's prompt requires before forwarding.

**Live, Claude Sonnet 4.6**, summarized history at 1,000 agents, 30 paired: upstream 26/30 right with 1 harmful, fork 29/30 with 0 (0 vs 3 discordant, p = 0.25, not significant at this size). The stronger model copes better with 1,000 bare names; upstream's misses were two extra confirmation questions on an explicit "send the weekly report draft" and one new dinner search reused into a look-alike `Park Avenue dinner booking` (the harmful one).

**Cost of the IA's first call**

| Agents | Haiku input tokens / decision (upstream → fork) | Sonnet $ / 100 decisions (upstream → fork) |
|---|---|---|
| 10 | 7.5k → 7.9k (+5%) | |
| 1,000 | 27.9k → 11.9k (−57%) | 10.91 → 4.39 |

**Mock oracle**, summarized history: upstream 21/30 at 10, 200 and 1,000 agents, fork 30/30 at all three. With the result line still in the history, both 33/33.

**Which part does the work.** Each variant switches one part of the fork off, using its settings, on the hardest cell (Haiku 5.5, 1,000 agents, summarized history, 30 paired cases):

| Variant | Right | Wrong agent or duplicate | Input tokens / decision |
|---|---|---|---|
| Full fork | 30/30 | 0 | 11.9k |
| Cards only: every name listed, plus cards | 30/30 | 0 | 28.7k |
| Bounded list only: 100 most recent names, no cards or matching | 11/30 | 19 | 13.6k |
| No duplicate check | 30/30 | 0 | 11.7k |
| Upstream | 25/30 | 5 | 27.9k |

The cards buy the accuracy and the bounded list buys the cost. A bounded list without cards is much worse than upstream (14 vs 0 discordant, p < 0.001): owners drop out of view and the model creates a duplicate for nearly every follow-up, which is the trap in "keep the most recent K". The duplicate check never fired here, because the cards already put the owner in view; it is a safety net these cases don't exercise. The mock oracle shows the same pattern at 10, 200 and 1,000 agents.

**Held-out phrasings.** Ten new phrasings, one per scenario, written after the fix was frozen and committed before their only run (`533b914`), at 10 and 1,000 agents in both history conditions: upstream 40/40, fork 40/40, with the fork using 58% fewer input tokens at 1,000 agents. Upstream's duplicates did not reappear with this wording ("confirm the friday 2pm call with priya" found `Vercel Job Offer`), so its failures depend on phrasing; at its main-set rate (5 in 30), no failure in 10 tries happens by chance about one time in six. The fork did not regress.

**End to end.** Cases that end in an action (cancel or move a reminder, send a draft), with the routed agent actually running:

| History | Agents | Upstream: task done | Fork: task done |
|---|---|---|---|
| Haiku 5.5, in window | 10 and 1,000 | 30/30 | 30/30 |
| Haiku 5.5, summarized | 10 | 12/12 | 12/12 |
| Haiku 5.5, summarized | 1,000 | 9/12 | 12/12 |
| Sonnet 4.6, summarized | 1,000 | 10/12 | 12/12 |
| Haiku 5.5, held-out phrasings | 10 and 1,000 | 16/16 | 16/16 |

Upstream's Haiku failures are the gym cases: the new "Gym reminder routine" agents list only their own reminders, find none, and the gym reminder stays active. Its Sonnet "failures" are the two confirmation questions before sending; nothing was sent yet. Draft sends succeed even when misrouted, because Gmail drafts are account-wide; reminders are not. With the oracle mock, upstream completes 6 of 12 with summarized history at every size and the fork 12 of 12.

## 5. How the experiments shaped the fix

1. **Measure upstream first** (`853718f`). With the owner's result line still in the chat, upstream routed every case; after summarization it found the owner for 21 of 30. The problem was ownership lost at the fold, not list length, so the fix records ownership outside the chat history.
2. **A finished task went missing at 200+ agents.** The first version of the bounded list hid `Flight Receipts Search`, which owns nothing open, and nothing matched ("receipts" is not "receipt"). Each agent now keeps its first instruction as a purpose that is matched and never rewritten, and plurals are folded.
3. **The duplicate check nearly held different people.** The first similarity rule treated "Email to Sam Park" as a duplicate of "Email to Sam Lee" because both share "email" and "sam"; words common to agent names no longer count.
4. **The first live run found two problems.** A question answerable from the summary counted as a routing miss, so every case now needs an agent to act, in three phrasings; and the model drafted an email itself from a card's contact, so the prompt says cards are for choosing an agent (`1d358d2`).
5. **Strict accuracy hid what mattered.** The fork's only live miss was a confirmation question OpenPoke's prompt requires, so wrong-agent and duplicate outcomes are reported separately (`4deeae7`).
6. **A code review** found eight problems, including drafts sent from Gmail itself staying "open" forever and a database error failing the whole turn (`e73eed5`); the eval results did not change.
7. **The ablation and held-out runs above** confirmed which parts matter and that the gain depends on phrasing.
8. **End to end.** Scoring only the routing decision could not show whether work actually happened, so a mode that lets the routed agent run was added; it confirmed that upstream's misroutes leave reminders active and that the fork's routing completes the task.

## 6. What got worse, and limits

- **Small rosters pay a little more.** Cards add about 5% input at 10 agents. Upstream's list is cheaper until somewhere between 10 and 200 agents.
- **Cards can tempt the model to act itself.** In an early live run the model drafted an email from a card's contact instead of delegating; the prompt now says cards are for choosing an agent. Worth watching in a larger run.
- **Lexical matching.** Plurals are folded, but nicknames, misspellings and other languages are not handled ("bob" won't find `robert@...`).
- **The summarizer still drops agent names.** The cards make up for it here; asking the summarizer to keep the owning agent for open items is a natural next step, best judged on a live model.
- **Per-turn work scales with the roster.** The list is rebuilt from the database on every message: about 3.5 ms at 200 agents and 16 ms at 1,000, against seconds for the model call. Well past that, an index kept up to date when facts are written would replace the full scan. Similarly, a capped execution history still reads the agent's whole journal file before trimming; tokens are bounded, file reads are not.
- **The end-to-end executor is scripted.** It shows whether the routed agent *can* do the task with what it sees, not whether a live execution model *would*. Replies and forwards are scored on routing only.
- **Small, synthetic eval.** 11 scenarios in 3 phrasings plus 10 held-out phrasings, one model run each; the Sonnet difference is not significant at n = 30, and on the held-out phrasings upstream made no mistakes. Worlds are generated, not grown from real use.

## 7. Other problems found

Fixed, each with a test:

- **Retired default model.** Every role was hard-coded to `anthropic/claude-sonnet-4`, which OpenRouter no longer serves, so a fresh install fails on every call. Default is now `anthropic/claude-sonnet-4.6`, and each role and the base URL can be set from the environment.
- **`wait` leaked text.** The loop asked the model again after a wait-only turn and showed whatever came next.
- **Gmail watcher looked back 10 months.** `newer_than:10m` means months in Gmail search; it now asks for `after:<epoch seconds>`.
- **Phantom tool.** The prompt told the IA to use `reacttomessage`, which OpenPoke never defines.
- **`roster.json`** was opened for writing before the lock was taken, and a parse error reset the roster to `[]`.
- **Duplicated instruction and unlogged reminder runs** (see capped execution memory).

Flagged, not fixed:

- **Open on the LAN.** The server binds `0.0.0.0` with CORS `*` and no auth, while holding Gmail access. A fix needs a token or a localhost bind plus matching changes in the six Next.js proxy routes.
- **Sends are gated by prompt text only.** "Show drafts before sending" is an instruction, not a check; email text reaches agents that can reply and forward. A code-level approval (a pending action approved on a user turn) is the fix.
- **Fan-in.** One global result batch and no serialization of IA turns from user messages, agent results, reminders and the watcher.
- **Smaller:** the Gmail account is forgotten on restart; the scheduler overwrites an agent's edit to its own reminder made during that reminder's run; DST is wrong for recurring reminders created in UTC+0 zones; the log formatter drops every `extra=` field.

## 8. Reproduce

```bash
make setup          # venv with the server and dev dependencies (any Python 3.10+; PYTHON=... to choose)
make test           # 55 tests, no network
make eval           # mock routing eval, both arms, a few minutes, no key
make eval-e2e       # mock eval where the routed agent really runs, no key
make eval-ablation  # mock eval with one part switched off at a time, no key
make eval-replay    # every recorded live run, no key
ANTHROPIC_API_KEY=... python evals/run.py --live anthropic:claude-haiku-5-5 --sizes 10,1000
```

`make eval` creates the pinned upstream worktree under `.arms/` on first use. Live runs read `ANTHROPIC_API_KEY` or `OPENROUTER_API_KEY` from the environment or `.env`, cap real requests per arm (`--max-requests`), and write to `evals/results/live/<model>/`.
