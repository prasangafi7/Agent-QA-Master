"""Agent QA Master: one command runs the whole QA team against a chatbot.

  Test Planner -> User Simulators (parallel) -> Judges (parallel) -> Judge decision -> Bug Analyst -> Reporter

Usage:
  python -m qa_team.main                                  # full run against TARGET_URL (buggy bot, port 8001)
  python -m qa_team.main --target-url http://127.0.0.1:8000   # the clean bot
  python -m qa_team.main --from-run runs/20261212-163256      # reuse saved transcripts (and verdicts), redo the rest

Output in runs/<time>/: scenarios.json, transcripts.json, verdicts.json, decision.json, bugs.json,
report.md (the bug report) and run_log.json (time, agent runs and tool calls per stage).
"""
import argparse
import asyncio
import json
import shutil
import time
from datetime import datetime
from pathlib import Path

from .display import severity as show_severity
from .models import FAST_MODEL, RUNS_DIR, STRONG_MODEL, TARGET_URL
from .reporting import analyse_bugs, build_report_md, compute_stats, write_summary
from .workflow import decide_next_round, judge_transcripts, plan_scenarios, run_conversations


class RunLog:
    """Time, agent runs and tool calls per stage, saved as run_log.json (for the report and evaluation)."""

    def __init__(self):
        self.stages: list[dict] = []
        self.start = time.time()

    def add(self, stage: str, agent: str, model: str, seconds: float, agent_runs: int, **extra) -> None:
        self.stages.append({"stage": stage, "agent": agent, "model": model, "seconds": round(seconds, 1),
                            "agent_runs": agent_runs, **extra})
        print(f"   [{stage}: {seconds:.1f}s, {agent_runs} agent run(s)]")

    def to_dict(self) -> dict:
        return {"total_seconds": round(time.time() - self.start, 1),
                "total_agent_runs": sum(s["agent_runs"] for s in self.stages), "stages": self.stages}


def save(run_dir: Path, name: str, data) -> None:
    (run_dir / name).write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


def load(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


async def main() -> None:
    parser = argparse.ArgumentParser(description="Run the Agent QA Master team.")
    parser.add_argument("--scenarios", type=int, default=9)
    parser.add_argument("--target-url", default=TARGET_URL)
    parser.add_argument("--from-run", help="reuse transcripts.json (and verdicts.json) of an earlier run")
    parser.add_argument("--rejudge", action="store_true", help="with --from-run: judge again, ignore saved verdicts")
    args = parser.parse_args()

    run_dir = RUNS_DIR / datetime.now().strftime("%Y%m%d-%H%M%S")
    run_dir.mkdir(parents=True)
    log = RunLog()
    print(f"Run folder: {run_dir}\nTarget: {args.target_url}")
    src = Path(args.from_run) if args.from_run else None
    if src and not (src / "transcripts.json").exists():
        raise SystemExit(f"No transcripts.json in {src}")

    # 1-2) scenarios and conversations ----------------------------------------------------------------
    if src:
        for name in ("scenarios.json", "transcripts.json"):
            if (src / name).exists():
                shutil.copy(src / name, run_dir / name)
        transcripts = load(run_dir / "transcripts.json")
        print(f"1-2) Reusing {len(transcripts)} transcripts from {src}")
    else:
        t = time.time()
        print("1) Test Planner is writing scenarios...")
        scenarios = await plan_scenarios(args.scenarios)
        save(run_dir, "scenarios.json", scenarios)
        if not scenarios:
            raise SystemExit("The Test Planner saved no scenarios. Check the model and try again.")
        for s in scenarios:
            print(f"   {s['id']:7} {s['persona']:15} {s['category']:13} {s['goal'][:70]}")
        log.add("plan", "TestPlanner", STRONG_MODEL, time.time() - t, 1, scenarios=len(scenarios))

        t = time.time()
        print("2) User Simulators are talking to the chatbot...")
        conversations = await run_conversations(scenarios, args.target_url)
        transcripts = [c.to_dict() for c in conversations]
        save(run_dir, "transcripts.json", transcripts)
        retries = sum(c.retried for c in conversations)
        log.add("converse", "UserSimulator", FAST_MODEL, time.time() - t, len(conversations) + retries,
                turns=sum(len(c.turns) for c in conversations), retries=retries,
                errors=sum(len(c.errors) for c in conversations))

    # 3) judging -----------------------------------------------------------------------------------------
    t = time.time()
    if src and (src / "verdicts.json").exists() and not args.rejudge:
        shutil.copy(src / "verdicts.json", run_dir / "verdicts.json")
        results = load(run_dir / "verdicts.json")
        print(f"3) Reusing verdicts from {src}")
    else:
        print(f"3) Judges are reading {len(transcripts)} transcripts...")
        results = await judge_transcripts(transcripts)
        save(run_dir, "verdicts.json", results)
        log.add("judge", "Judge", STRONG_MODEL, time.time() - t, sum(r.get("judge_runs", 0) for r in results),
                tool_calls=sum(sum(r.get("tool_calls", {}).values()) for r in results))

    t = time.time()
    print("4) Judge decides about another round...")
    decision = await decide_next_round(results)
    save(run_dir, "decision.json", decision)
    print(f"   test_deeper={decision['test_deeper']}: {decision['focus_areas'][:120]}")
    log.add("decide", "Judge_Decider", STRONG_MODEL, time.time() - t, 1)

    # 5) bug analysis ------------------------------------------------------------------------------------
    t = time.time()
    print("5) Bug Analyst is grouping failures into bugs...")
    analysis = await analyse_bugs(results)
    bugs = analysis["bugs"]
    save(run_dir, "bugs.json", bugs)
    for b in bugs:
        print(f"   {b['id']:7} {show_severity(b['severity']):11} {b['spec_ref']:7} {b['occurrences']:2}x  {b['title'][:70]}")
    log.add("analyse", "BugAnalyst", STRONG_MODEL, time.time() - t, analysis["analyst_runs"],
            refused=analysis["refused"], grouped_by_code=analysis["grouped_by_code"],
            refusal_reasons=analysis["refusals"][:20])

    # 6) report ------------------------------------------------------------------------------------------
    t = time.time()
    print("6) Reporter is writing the bug report...")
    stats = compute_stats(transcripts, results, bugs)
    text = await write_summary(stats, bugs)
    report = build_report_md(run_dir.name, args.target_url, stats, bugs, analysis["verdicts"], transcripts,
                             text, decision, results)
    (run_dir / "report.md").write_text(report, encoding="utf-8")
    log.add("report", "Reporter", FAST_MODEL, time.time() - t, text["reporter_runs"], refused=text["refused"])

    save(run_dir, "run_log.json", {**log.to_dict(), "stats": stats})
    print(f"\nDone in {log.to_dict()['total_seconds']}s: {stats['bugs']} bugs "
          f"({', '.join(f'{k} {v}' for k, v in stats['bugs_by_severity'].items())}).")
    print(f"Report: {run_dir / 'report.md'}")


if __name__ == "__main__":
    asyncio.run(main())
