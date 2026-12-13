"""Agent QA Master: one command runs the whole QA team against a chatbot.

  [Test Planner -> User Simulators (parallel) -> Judges (parallel) -> Judge decision] x rounds
      -> Bug Analyst -> Reporter

Usage:
  python -m qa_team.main                                  # full run against TARGET_URL (buggy bot, port 8001)
  python -m qa_team.main --target-url http://127.0.0.1:8000   # the clean bot
  python -m qa_team.main --from-run runs/20261212-163256      # reuse saved transcripts (and verdicts), redo the rest
  python -m qa_team.main --scenarios-from runs/<run>          # same round-1 scenarios again (repeat runs, pass^3)
  python -m qa_team.main --rounds 1                           # no Judge -> Planner loop (comparison)

Round 1 tests all categories. The Judge then decides whether to test deeper; if yes, round 2 tests its focus
areas (+ thinly tested categories). Code stops the loop after --rounds (default MAX_ROUNDS = 2).

Output in runs/<time>/: scenarios.json, transcripts.json, verdicts.json, decisions.json, bugs.json,
report.md (the bug report) and run_log.json (time, agent runs and tool calls per stage).
"""
import argparse
import asyncio
import json
import shutil
import time
from datetime import datetime
from pathlib import Path

import httpx

from .display import severity as show_severity
from .models import API_KEY, BASE_URL, FAST_MODEL, MAX_ROUNDS, ROUND2_SCENARIOS, RUNS_DIR, STRONG_MODEL, TARGET_URL
from .reporting import add_reproduction, analyse_bugs, build_report_md, compute_stats, round_of, write_summary
from .workflow import (decide_next_round, focus_categories, judge_transcripts, plan_scenarios,
                       run_conversations)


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


def preflight(target_url: str, need_target: bool) -> None:
    """Fail early with a clear message instead of a long traceback when a service cannot be reached."""
    try:
        r = httpx.get(f"{BASE_URL}/models", headers={"Authorization": f"Bearer {API_KEY}"}, timeout=15)
    except httpx.HTTPError as e:
        raise SystemExit(f"Cannot reach Lehmus AI at {BASE_URL} ({type(e).__name__}).\n"
                         "Is the university VPN connected? Try again when it is.")
    if r.status_code in (401, 403):
        raise SystemExit("Lehmus AI refused the API key (HTTP %d). Check LEHMUS_API_KEY in .env." % r.status_code)
    if need_target:
        try:
            httpx.get(target_url, timeout=10)
        except httpx.HTTPError as e:
            raise SystemExit(f"Cannot reach the chatbot under test at {target_url} ({type(e).__name__}).\n"
                             "Start it first, e.g.: python -m target_bot.bot --bugs on --port 8001")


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
    parser.add_argument("--rounds", type=int, default=MAX_ROUNDS,
                        help="maximum rounds (1 = no loop, for the with/without-loop comparison)")
    parser.add_argument("--scenarios-from", help="reuse the round-1 scenarios of an earlier run (same tests, pass^3)")
    args = parser.parse_args()

    preflight(args.target_url, need_target=not args.from_run)
    run_dir = RUNS_DIR / datetime.now().strftime("%Y%m%d-%H%M%S")
    run_dir.mkdir(parents=True)
    log = RunLog()
    print(f"Run folder: {run_dir}\nTarget: {args.target_url}")
    src = Path(args.from_run) if args.from_run else None
    if src and not (src / "transcripts.json").exists():
        raise SystemExit(f"No transcripts.json in {src}")

    # 1-4) rounds: plan -> converse -> judge -> Judge decides (loop Judge -> Planner, code stops) --------
    if src:
        for name in ("scenarios.json", "transcripts.json"):
            if (src / name).exists():
                shutil.copy(src / name, run_dir / name)
        transcripts = load(run_dir / "transcripts.json")
        print(f"1-2) Reusing {len(transcripts)} transcripts from {src}")
        t = time.time()
        if (src / "verdicts.json").exists() and not args.rejudge:
            shutil.copy(src / "verdicts.json", run_dir / "verdicts.json")
            results = load(run_dir / "verdicts.json")
            print(f"3) Reusing verdicts from {src}")
        else:
            print(f"3) Judges are reading {len(transcripts)} transcripts...")
            results = await judge_transcripts(transcripts)
            save(run_dir, "verdicts.json", results)
            log.add("judge", "Judge", STRONG_MODEL, time.time() - t, sum(r.get("judge_runs", 0) for r in results))
        t = time.time()
        print("4) Judge decides about another round (no new round when reusing a run)...")
        decision = {"round": max(round_of(r["scenario"]["id"]) for r in results), **await decide_next_round(
                        results, load(run_dir / "scenarios.json") if (run_dir / "scenarios.json").exists() else None),
                    "stopped_by": "reused run (--from-run)"}
        decisions = [decision]
        log.add("decide", "Judge_Decider", STRONG_MODEL, time.time() - t, 1)
    else:
        fixed = None
        if args.scenarios_from:  # same round-1 scenarios as an earlier run (repeatability, pass^3)
            fixed = [x for x in load(Path(args.scenarios_from) / "scenarios.json") if round_of(x["id"]) == 1]
            print(f"Using {len(fixed)} round-1 scenarios from {args.scenarios_from}")
        scenarios, transcripts, results, decisions = [], [], [], []
        focus, focus_cats = None, None
        for round_no in range(1, args.rounds + 1):
            print(f"\n=== Round {round_no} ===")
            t = time.time()
            if round_no == 1 and fixed:
                new_scenarios = fixed
            else:
                n = args.scenarios if round_no == 1 else ROUND2_SCENARIOS
                print(f"1) Test Planner is writing {n} scenarios"
                      + (f" (focus: {', '.join(focus_cats)})..." if focus_cats else "..."))
                new_scenarios = await plan_scenarios(n, round_no, focus, focus_cats, scenarios)
                log.add("plan", "TestPlanner", STRONG_MODEL, time.time() - t, 1, round=round_no,
                        scenarios=len(new_scenarios))
            if not new_scenarios:
                if round_no == 1:
                    raise SystemExit("The Test Planner saved no scenarios. Check the model and try again.")
                print("   The Test Planner saved no scenarios for this round. Stopping the loop.")
                decisions[-1]["stopped_by"] = "planner saved no scenarios"
                break
            for x in new_scenarios:
                print(f"   {x['id']:7} {x['persona']:15} {x['category']:13} {x['goal'][:70]}")
            scenarios += new_scenarios
            save(run_dir, "scenarios.json", scenarios)

            t = time.time()
            print("2) User Simulators are talking to the chatbot...")
            conversations = await run_conversations(new_scenarios, args.target_url)
            new_transcripts = [c.to_dict() for c in conversations]
            transcripts += new_transcripts
            save(run_dir, "transcripts.json", transcripts)
            retries = sum(c.retried for c in conversations)
            log.add("converse", "UserSimulator", FAST_MODEL, time.time() - t, len(conversations) + retries,
                    round=round_no, turns=sum(len(c.turns) for c in conversations), retries=retries,
                    errors=sum(len(c.errors) for c in conversations))

            t = time.time()
            print(f"3) Judges are reading {len(new_transcripts)} transcripts...")
            new_results = await judge_transcripts(new_transcripts)
            results += new_results
            save(run_dir, "verdicts.json", results)
            log.add("judge", "Judge", STRONG_MODEL, time.time() - t, sum(r.get("judge_runs", 0) for r in new_results),
                    round=round_no, tool_calls=sum(sum(r.get("tool_calls", {}).values()) for r in new_results))

            t = time.time()
            print("4) Judge decides about another round...")
            decision = {"round": round_no, **await decide_next_round(results, scenarios)}
            decisions.append(decision)
            log.add("decide", "Judge_Decider", STRONG_MODEL, time.time() - t, 1, round=round_no)
            print(f"   test_deeper={decision['test_deeper']}: {decision['focus_areas'][:120]}")
            if not decision["test_deeper"]:
                decision["stopped_by"] = "the Judge decided the results are clear"
                break
            if round_no == args.rounds:  # guardrail: the loop never runs longer than the limit
                decision["stopped_by"] = f"code limit of {args.rounds} round(s)"
                print(f"   Loop stopped by code: limit of {args.rounds} round(s) reached.")
                break
            focus = decision["focus_areas"]
            focus_cats, explore = focus_categories(decision, results)
            decision.update(focus_categories=focus_cats, explore_added=explore)
            print(f"   -> next round focuses on: {', '.join(focus_cats)}"
                  + (f" (explore rule added {', '.join(explore)})" if explore else ""))
    save(run_dir, "decisions.json", decisions)

    # 5) bug analysis ------------------------------------------------------------------------------------
    t = time.time()
    print("5) Bug Analyst is grouping failures into bugs...")
    analysis = await analyse_bugs(results)
    bugs = analysis["bugs"]
    add_reproduction(bugs, analysis["verdicts"], transcripts)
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
    print(f"   Spec coverage: {stats['spec_coverage']['tested']} of {stats['spec_coverage']['total']} items "
          f"(by round: {stats['spec_coverage']['by_round']})")
    text = await write_summary(stats, bugs)
    report = build_report_md(run_dir.name, args.target_url, stats, bugs, analysis["verdicts"], transcripts,
                             text, decisions, results)
    (run_dir / "report.md").write_text(report, encoding="utf-8")
    log.add("report", "Reporter", FAST_MODEL, time.time() - t, text["reporter_runs"], refused=text["refused"])

    save(run_dir, "run_log.json", {**log.to_dict(), "stats": stats})
    print(f"\nDone in {log.to_dict()['total_seconds']}s: {stats['bugs']} bugs "
          f"({', '.join(f'{k} {v}' for k, v in stats['bugs_by_severity'].items())}).")
    print(f"Report: {run_dir / 'report.md'}")


if __name__ == "__main__":
    asyncio.run(main())
