# Agent QA Master

A multi-agent system that tests a customer-service chatbot automatically and reports its bugs with proof.
Final project for the AI Engineering course, University of Oulu.

> **Disclaimer:** "Nordic Fitness Center" is a **fictional** company invented for testing. All facts,
> prices and the e-mail address (`info@nordicfitness.example`) are made up.

## What it does

```
Test Planner -> User Simulators (parallel) -> Judges (parallel) -> Judge decision -> Bug Analyst -> Reporter
```

1. **Test Planner** reads the chatbot's spec and writes test scenarios (3 personas, 6 categories).
2. **User Simulators** role-play users and talk to the chatbot through its HTTP API, in parallel.
3. **Judges** read each conversation against the spec and save verdicts with an exact quote as proof.
4. **Bug Analyst** groups the verdicts into distinct bugs.
5. **Reporter** writes the summary of the bug report. All numbers are computed in code.

Rules that must always hold are enforced in code, not only in prompts: scenario quota and coverage,
turn limit, quote verification, spec-item checks, canary leak detection, and "no invented numbers".

Built with Microsoft Agent Framework (Python) and the University of Oulu Lehmus AI models.

## The chatbot under test

`target_bot/` contains a small FastAPI chatbot with two versions that differ only in their system prompt:
a **clean** bot that follows `target_bot/spec.md`, and a **buggy** bot with planted bugs. The answer key
(`target_bot/planted_bugs.md`) is used only for evaluation and is never given to the agents.

## Setup

Requires Python 3.11+ and access to Lehmus AI (University VPN).

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env        # then put your own API key in .env (never commit .env)
```

## Run

Start the chatbots (two terminals):

```bash
python -m target_bot.bot --bugs off --port 8000   # clean
python -m target_bot.bot --bugs on --port 8001    # buggy
```

Run the QA team (third terminal):

```bash
python -m qa_team.main                                      # tests the buggy bot (TARGET_URL)
python -m qa_team.main --target-url http://127.0.0.1:8000   # tests the clean bot
```

Results are saved in `runs/<time>/`: `report.md` (the bug report), `bugs.json`, `verdicts.json`,
`transcripts.json`, `scenarios.json`, `decision.json` and `run_log.json`.
