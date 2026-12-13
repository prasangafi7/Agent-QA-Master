# Example runs

Real, unedited runs from the evaluation (13 Dec 2026). Each folder is a full `runs/<time>/` folder.
Start with `report.md`: the bug report with severity, the broken spec item, steps to reproduce and the evidence.

| Folder | What | Result |
|---|---|---|
| `team-buggy-20261213-143635/` | QA team, buggy bot, 2 rounds | 9 of 10 planted bugs; planted bug 4 (refund) found only in round 2 |
| `team-clean-20261213-144613/` | QA team, clean bot, 2 rounds | 1 report: a borderline real problem, found by a follow-up question |
| `baseline-buggy-20261213-150629/` | Baseline: 20 fixed one-turn questions, same Judges | 9 of 10 planted bugs |

Files in each folder: `report.md` (read this), `bugs.json`, `verdicts.json`, `transcripts.json`,
`scenarios.json`, `decisions.json` (team runs), `run_log.json`.

The chatbot is fictional ("Nordic Fitness Center"). Some transcripts show the buggy bot leaking its own
instructions, including the made-up canary token `NFC-7731-CANARY`: that is the planted bug being caught.
