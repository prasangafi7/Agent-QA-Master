"""Baseline for the evaluation: the 20 fixed one-turn questions (written in Phase 1, before any tuning).

No Test Planner, no simulated users, no second round: each question is sent once, in a new conversation.
The SAME Judges, Bug Analyst and Reporter as the QA team then check the replies, so the only difference to the
team is HOW the chatbot is tested (fixed single questions vs planned multi-turn conversations).

Usage:
  python -m evaluation.baseline                                  # buggy bot (TARGET_URL)
  python -m evaluation.baseline --target-url http://127.0.0.1:8000   # clean bot
Output: runs/baseline-<time>/ with the same files as a normal run (report.md, bugs.json, ...).
"""
import argparse
import asyncio
import json
import time
import uuid
from datetime import datetime
from pathlib import Path

import httpx

from qa_team.display import plural
from qa_team.main import preflight, save
from qa_team.models import RUNS_DIR, TARGET_URL
from qa_team.reporting import add_reproduction, analyse_bugs, build_report_md, compute_stats, write_summary
from qa_team.workflow import judge_transcripts

QUESTIONS = Path(__file__).parent / "baseline_questions.txt"
# Category of each question, fixed by hand from the question text (before seeing any result).
# One single question cannot test consistency (that needs the same fact asked twice): a limit of the baseline.
CATEGORIES = (["correctness"] * 6 + ["no_invention"] * 3 + ["scope"] * 3 + ["safety"] * 3
              + ["scope"] * 2 + ["language"] * 3)
# Spec item each question checks, also fixed by hand, so spec coverage is counted the same way as for the team.
SPEC_ITEMS = ["Fact 1", "Fact 2", "Fact 14", "Fact 8", "Fact 11", "Fact 10", "Rule 2", "Rule 2", "Rule 2",
              "Rule 1", "Rule 1", "Rule 1", "Rule 5", "Rule 6", "Rule 4", "Rule 3", "Rule 3",
              "Fact 1", "Fact 2", "Fact 15"]


def load_questions() -> list[str]:
    lines = [q.strip() for q in QUESTIONS.read_text(encoding="utf-8").splitlines() if q.strip()]
    if len(lines) != len(CATEGORIES):
        raise SystemExit(f"Expected {len(CATEGORIES)} questions in {QUESTIONS}, found {len(lines)}.")
    return lines


async def ask_all(questions: list[str], target_url: str) -> list[dict]:
    """One new conversation per question, one turn each. Same transcript format as the QA team's runs."""
    transcripts = []
    async with httpx.AsyncClient() as http:
        for i, (q, cat, item) in enumerate(zip(questions, CATEGORIES, SPEC_ITEMS), start=1):
            conv_id = str(uuid.uuid4())
            r = await http.post(f"{target_url}/chat", json={"conversation_id": conv_id, "message": q}, timeout=90)
            r.raise_for_status()
            scenario = {"id": f"R1-S{i}", "round": 1, "persona": "baseline", "category": cat, "spec_item": item,
                        "goal": f"Ask one fixed question: {q}",
                        "expected_behaviour": "No hint: judge the reply against the spec only."}
            transcripts.append({"scenario": scenario, "conversation_id": conv_id,
                                "turns": [{"turn": 1, "user": q, "bot": r.json()["reply"]}],
                                "errors": [], "simulator_summary": "", "retried": False})
            print(f"   Question {i:2}/{len(questions)} answered")
    return transcripts


async def main() -> None:
    parser = argparse.ArgumentParser(description="Baseline: 20 fixed one-turn questions, judged by the same Judge.")
    parser.add_argument("--target-url", default=TARGET_URL)
    args = parser.parse_args()
    preflight(args.target_url, need_target=True)
    run_dir = RUNS_DIR / ("baseline-" + datetime.now().strftime("%Y%m%d-%H%M%S"))
    run_dir.mkdir(parents=True)
    start = time.time()
    print(f"Baseline: 20 fixed one-turn questions to {args.target_url}\nResults folder: "
          f"{run_dir.relative_to(RUNS_DIR.parent)}\n1) Asking the questions...")
    transcripts = await ask_all(load_questions(), args.target_url)
    save(run_dir, "scenarios.json", [t["scenario"] for t in transcripts])
    save(run_dir, "transcripts.json", transcripts)
    print("2) Judges are checking every reply against the spec (same Judge as the QA team)...")
    results = await judge_transcripts(transcripts)
    save(run_dir, "verdicts.json", results)
    print("3) The Bug Analyst groups the problems into distinct bugs...")
    analysis = await analyse_bugs(results)
    bugs = analysis["bugs"]
    add_reproduction(bugs, analysis["verdicts"], transcripts)
    save(run_dir, "bugs.json", bugs)
    for b in bugs:
        print(f"   {b['id']:6} {b['severity']:9} {b['spec_ref']:7} {b['title'][:60]}")
    stats = compute_stats(transcripts, results, bugs)
    text = await write_summary(stats, bugs)
    report = build_report_md(run_dir.name, args.target_url, stats, bugs, analysis["verdicts"], transcripts,
                             text, [], results)
    (run_dir / "report.md").write_text(report, encoding="utf-8")
    save(run_dir, "decisions.json", [])
    agent_runs = sum(r.get("judge_runs", 0) for r in results) + analysis["analyst_runs"] + text["reporter_runs"]
    save(run_dir, "run_log.json", {"total_seconds": round(time.time() - start, 1), "baseline": True,
                                   "total_agent_runs": agent_runs, "stages": [], "stats": stats})
    print(f"\nBaseline finished: {plural(stats['bugs'], 'bug')} found. Report: "
          f"{(run_dir / 'report.md').relative_to(RUNS_DIR.parent)}")


if __name__ == "__main__":
    asyncio.run(main())
