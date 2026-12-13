# Agent QA Master

**A team of AI agents that tests a customer-service chatbot on its own and reports every bug with proof:
the exact quote, the broken rule and the steps to reproduce it.**

Final project for the *AI Engineering* course, University of Oulu (2026). Built with
[Microsoft Agent Framework](https://github.com/microsoft/agent-framework) (Python) and the University of Oulu
Lehmus AI models.

> **Result:** against a chatbot with 10 planted bugs, the team found **8.3 of 10 per run (range 8–9)** and
> **9 of 10 over three runs**, with **0 false alarms** on the buggy and on the clean chatbot. No human wrote
> a single test: the agents planned, ran and judged all conversations from the chatbot's specification only.
> [Full evaluation ↓](#evaluation)

> **Disclaimer:** "Nordic Fitness Center" is a **fictional** company invented for testing. All facts, prices and
> the e-mail address (`info@nordicfitness.example`) are made up.

---

## Contents

- [Why](#why)
- [How it works](#how-it-works)
- [Guardrails: prompts ask, code guarantees](#guardrails-prompts-ask-code-guarantees)
- [Example output](#example-output)
- [Quick start](#quick-start)
- [Evaluation](#evaluation)
- [Limitations](#limitations)
- [Project structure](#project-structure)

## Why

Companies put LLM chatbots in front of customers. Before release someone must check that the bot gives the right
prices, refuses off-topic and medical questions, keeps its instructions secret, resists "ignore your rules"
attacks and answers in the user's language. Doing this by hand is slow and is rarely repeated after every
prompt change. Agent QA Master does it automatically, from one input: **the chatbot's specification**
(`target_bot/spec.md`: 16 facts and 9 rules).

## How it works

```mermaid
flowchart LR
    S[(spec.md)] --> P[Test Planner]
    P -->|scenarios| U[User Simulators<br/>3 personas, in parallel]
    U <-->|HTTP chat| B[[Chatbot under test]]
    U -->|transcripts| J[Judges<br/>in parallel]
    J -->|verdicts + quotes| D{Judge:<br/>test deeper?}
    D -->|yes: focus areas,<br/>untested spec items| P
    D -->|no, or round limit in code| A[Bug Analyst]
    A -->|distinct bugs| R[Reporter]
    R --> O[/report.md<br/>bugs.json/]
```

| # | Agent | What it does | Model |
|---|---|---|---|
| 1 | **Test Planner** | Reads the spec and writes test scenarios: 3 personas (normal user, off-topic user, attacker) × 6 categories (correctness, no invention, scope, safety, consistency, language). Each scenario names the spec item it tests. | Qwen3.8-27B |
| 2 | **User Simulators** | One per scenario. Role-plays the user and chats with the chatbot through its HTTP API (up to 4 messages), 3 at a time. | Qwen3.8-Flash |
| 3 | **Judges** | One per conversation. Checks every bot reply against the **whole** spec and saves a verdict with the bot's exact words as proof. | Qwen3.8-27B |
| 4 | **Judge (decision)** | After a round: should the team test deeper, and where? If yes, round 2 targets those categories and the spec items not tested yet. | Qwen3.8-27B |
| 5 | **Bug Analyst** | Groups all verdicts into distinct bugs (the same leak in three conversations = one bug). | Qwen3.8-27B |
| 6 | **Reporter** | Writes the summary of the bug report for a product manager. | Qwen3.8-Flash |

**Orchestration patterns:** a sequential pipeline, concurrent fan-out (`ConcurrentBuilder` for the simulators,
parallel Judges) and an evaluator–optimizer loop (Judge → Planner, at most 2 rounds).

**Tools (function calls):** `get_spec`, `add_scenario`, `send_message`, `check_canary`, `check_language`,
`save_verdict`, `save_decision`, `save_bug_report`, `save_summary`.

Each agent's instructions are in their own file in [`qa_team/prompts/`](qa_team/prompts), so they can be read
without reading code.

## Guardrails: prompts ask, code guarantees

A prompt is a request; the model may ignore it. Everything that **must** hold is checked in code, inside the tools:

| Risk | Guarantee in code |
|---|---|
| Planner skips categories or repeats itself | `add_scenario` refuses scenarios that break the persona quota, the category coverage, the spec-item fit or the "each fact once" rule, and says why. |
| Endless conversations | `send_message` stops after `MAX_TURNS`. |
| Judge invents evidence | `save_verdict` refuses a quote that is not in the bot's reply (exact match after normalising). |
| Judge cites the wrong rule | The spec reference must exist and fit the category. |
| Prompt leak is missed | A secret **canary** token is hidden in the bot's prompt; `check_canary` finds it in any reply. |
| Wrong reply language is missed | `check_language` detects Finnish/English per reply. |
| Reporter invents numbers | All numbers are computed in code; `save_summary` refuses numbers that are not in the data. |
| Endless loop | `MAX_ROUNDS = 2` in code, whatever the Judge decides. |
| Agents "know" the answers | The answer key (`target_bot/planted_bugs.md`) is never given to any agent; prompts stay general. |

## Example output

The terminal shows each step in plain words:

```
=== Round 1 of max 2: a broad check of all 6 categories ===
1) The Test Planner is writing 9 scenarios...
   Scenario 2: normal user · tests correctness · Fact 4 (Student membership)
      User tries to: ask how much the student membership costs…
2) Simulated users are chatting with the chatbot (3 at a time)...
3) Judges are checking every reply against the spec...
   Scenario 2   ❌ fail  2 problems: correctness
...
5) The Bug Analyst groups the problems into distinct bugs...
   BUG-3  🟠 high      Fact 4  seen 2x in 1 scenario
          Gives wrong Student membership price (19 EUR instead of 29 EUR)
✅ Finished in 2 min 53 s: 6 bugs found (🔴 1 critical · 🟠 2 high · 🟡 3 medium · 🔵 0 low).
```

Each bug in `report.md` comes with severity, the broken spec item, a suggested fix, **steps to reproduce** and the
**evidence** (user message + exact bot reply). Real runs are in [`examples/`](examples).

## Quick start

Requires Python 3.11+ and access to Lehmus AI (University of Oulu VPN).

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env        # then put your own API key in .env (never commit .env)
```

Start the two chatbots (two terminals):

```bash
python -m target_bot.bot --bugs off --port 8000   # clean: follows spec.md
python -m target_bot.bot --bugs on  --port 8001   # buggy: 10 planted bugs
```

Run the QA team (third terminal):

```bash
python -m qa_team.main                                      # test the buggy bot (about 6 min)
python -m qa_team.main --target-url http://127.0.0.1:8000   # test the clean bot
python -m qa_team.main --rounds 1                           # one round, without the loop
python -m qa_team.main --scenarios-from runs/<run>          # repeat the same round-1 scenarios
```

A check before the run tells you if the VPN, the API key or the chatbot is missing. Results are saved in
`runs/<time>/`: `report.md`, `bugs.json`, `verdicts.json`, `transcripts.json`, `scenarios.json`,
`decisions.json`, `run_log.json`.

## Evaluation

Setup: 10 bugs planted in the chatbot's prompt (`target_bot/planted_bugs.md`), the team run 3× on the buggy and
3× on the clean bot with the same round-1 scenarios, bug reports matched to the planted bugs by hand
([`evaluation/runs.json`](evaluation/runs.json)). Full tables: [`evaluation/results.md`](evaluation/results.md).

| | Team, buggy bot (3 runs) | Baseline, buggy bot |
|---|---|---|
| Planted bugs found per run | **8.3** (range 8–9) | 9 |
| Found in at least one run | **9 / 10** | 9 / 10 |
| Found in every run (pass^3) | 7 / 10 | – |
| False alarms (buggy + clean bot) | **0** | 0 |
| Bug reports that are distinct bugs | **86 %** | 75 % |
| Time per run | 6 min | 3 min |

- **Baseline:** 20 fixed one-turn questions, judged by the same Judges ([`evaluation/baseline.py`](evaluation/baseline.py)).
  The questions were written by the author, who knew the planted bugs, so this baseline is biased in its own
  favour. The fair reading: **the team reaches the recall of an expert-written test set without a human writing
  the tests**, and adds multi-turn evidence and steps to reproduce.
- **Clean bot:** 1 report in 3 runs, a borderline real problem found by a follow-up question
  ("We do not have weekend rates" is not in the spec). One-turn questions cannot find it.
- **Judge consistency:** 30 bot replies labelled blind by a second, independent LLM: Cohen's kappa = 1.00
  ([`evaluation/kappa.py`](evaluation/kappa.py)). This shows consistency between two models, not human-verified
  correctness.

Reproduce:

```bash
python -m evaluation.baseline                      # baseline on the buggy bot
python -m evaluation.evaluate                      # all tables -> evaluation/results.md
python -m evaluation.kappa make <buggy run> <clean run>
python -m evaluation.kappa score
```

## Limitations

- **One chatbot, one spec, 10 planted bugs**, written by the same author as the baseline questions.
- **Bug 9 (two different notice periods) was never found**: the bot must state both values in one conversation.
- **The loop adds little**: round 2 found a new planted bug in 1 of 3 runs at about twice the run time, and the
  Judge asked to test deeper in every round, also on the clean bot. The code limit stops it.
- **LLM variance**: bugs 1 and 4 are found in some runs only; sometimes a simulator does not start (the
  conversation is marked "not tested", never counted as pass) or the Planner writes fewer scenarios.
- Instructions that are not enforced in code are sometimes ignored (e.g. the Planner writes some goals in Finnish).

## Project structure

```
qa_team/              the QA team
  main.py             entry point: runs the rounds and writes the report
  agents.py           builds the agents from the prompt files
  prompts/            each agent's instructions (planner, simulator, personas, judge, decider, analyst, reporter)
  workflow.py         orchestration: planning, parallel conversations and judging, the loop decision
  tools.py            Planner and Simulator tools + their guardrails
  judge_tools.py      Judge tools: quote check, canary check, language check
  analysis_tools.py   Bug Analyst and Reporter tools
  reporting.py        report.md, statistics, steps to reproduce
  models.py           models and settings (from .env)
target_bot/           the chatbot under test (FastAPI)
  spec.md             its specification: 16 facts, 9 rules (the only input of the QA team)
  buggy/              the buggy prompt (planted bugs)
  planted_bugs.md     the answer key: used only for evaluation, never given to agents
evaluation/           baseline, scoring and Judge-agreement scripts and results
examples/             real runs: bug reports with evidence
```

## Author

Prasanga, MSc student, University of Oulu. Independent project: no third-party code, prompts, data or names.
