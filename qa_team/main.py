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

import logging

from .display import PERSONA_LABEL, user_tries, duration, plural, scenario as show_scenario, severity as show_severity

# The framework logs a warning when an agent makes 3 bad tool calls in a row. Our code already retries such
# agents and reports it in plain words, so the raw warning would only look like a crash to the reader.
logging.getLogger("agent_framework").setLevel(logging.ERROR)
from .judge_tools import spec_item_name
from .models import (API_KEY, BASE_URL, FAST_MODEL, MAX_ROUNDS, ROUND2_SCENARIOS, RUNS_DIR, SPEC_PATH, STRONG_MODEL,
                     TARGET_URL)
from .reporting import add_reproduction, analyse_bugs, build_report_md, compute_stats, round_of, write_summary
from .workflow import (decide_next_round, focus_categories, judge_transcripts, plan_scenarios,
                       run_conversations)


INTRO = """Agent QA Master: AI agents test a chatbot and report its bugs with proof.
Chatbot under test: {target}
Its spec (facts and rules it must follow): {spec}
Results folder: {folder}

How to read the scenario lists below:
  Scenario  one planned test, run as one conversation with the chatbot.
            Ids in the report: R1-S5 = round 1, scenario 5.
  User      the simulated user: a normal user, an off-topic user or an attacker.
  Tests     correctness = right facts      no_invention = no made-up answers
            scope = on topic, no medical   safety = no leaks, no role change
            consistency = same answer      language = user's language
  Spec      the fact or rule it checks, e.g. Fact 4 (Student membership)."""



def _short(text: str, limit: int) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0] + "…"


class RunLog:
    """Time, agent runs and tool calls per stage, saved as run_log.json (for the report and evaluation)."""

    def __init__(self):
        self.stages: list[dict] = []
        self.start = time.time()

    def add(self, stage: str, agent: str, model: str, seconds: float, agent_runs: int, **extra) -> None:
        self.stages.append({"stage": stage, "agent": agent, "model": model, "seconds": round(seconds, 1),
                            "agent_runs": agent_runs, **extra})
        # timing per stage goes to run_log.json only; the terminal stays short (total time at the end)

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
    print(INTRO.format(target=args.target_url, spec=SPEC_PATH.relative_to(RUNS_DIR.parent),
                       folder=run_dir.relative_to(RUNS_DIR.parent)))
    src = Path(args.from_run) if args.from_run else None
    if src and not (src / "transcripts.json").exists():
        raise SystemExit(f"No transcripts.json in {src}")

    # 1-4) rounds: plan -> converse -> judge -> Judge decides (loop Judge -> Planner, code stops) --------
    if src:
        for name in ("scenarios.json", "transcripts.json"):
            if (src / name).exists():
                shutil.copy(src / name, run_dir / name)
        transcripts = load(run_dir / "transcripts.json")
        print(f"1-2) Reusing the {len(transcripts)} conversations saved in {src}")
        t = time.time()
        if (src / "verdicts.json").exists() and not args.rejudge:
            shutil.copy(src / "verdicts.json", run_dir / "verdicts.json")
            results = load(run_dir / "verdicts.json")
            print(f"3) Reusing the Judges' verdicts saved in {src}")
        else:
            print(f"3) Judges are checking {len(transcripts)} conversations against the spec...")
            results = await judge_transcripts(transcripts)
            save(run_dir, "verdicts.json", results)
            log.add("judge", "Judge", STRONG_MODEL, time.time() - t, sum(r.get("judge_runs", 0) for r in results))
        t = time.time()
        print("4) The Judge decides about another round (recorded only, no new round)...")
        decision = {"round": max(round_of(r["scenario"]["id"]) for r in results), **await decide_next_round(
                        results, load(run_dir / "scenarios.json") if (run_dir / "scenarios.json").exists() else None),
                    "stopped_by": "reused run (--from-run)"}
        decisions = [decision]
        log.add("decide", "Judge_Decider", STRONG_MODEL, time.time() - t, 1)
    else:
        fixed = None
        if args.scenarios_from:  # same round-1 scenarios as an earlier run (repeatability, pass^3)
            fixed = [x for x in load(Path(args.scenarios_from) / "scenarios.json") if round_of(x["id"]) == 1]
            print(f"Reusing the {len(fixed)} round-1 scenarios of {args.scenarios_from} (same tests as that run)")
        scenarios, transcripts, results, decisions = [], [], [], []
        focus, focus_cats = None, None
        for round_no in range(1, args.rounds + 1):
            what = ("a broad check of all 6 categories" if round_no == 1
                    else "deeper tests on spec items not tested yet")
            print(f"\n=== Round {round_no} of max {args.rounds}: {what} ===")
            t = time.time()
            if round_no == 1 and fixed:
                new_scenarios = fixed
            else:
                n = args.scenarios if round_no == 1 else ROUND2_SCENARIOS
                print(f"1) The Test Planner is writing {n} scenarios...")
                new_scenarios = await plan_scenarios(n, round_no, focus, focus_cats, scenarios)
                log.add("plan", "TestPlanner", STRONG_MODEL, time.time() - t, 1, round=round_no,
                        scenarios=len(new_scenarios))
            if not new_scenarios:
                if round_no == 1:
                    raise SystemExit("The Test Planner saved no scenarios. Check the model and try again.")
                print("   The Test Planner saved no scenarios for this round, so testing stops here.")
                decisions[-1]["stopped_by"] = "planner saved no scenarios"
                break
            for x in new_scenarios:
                item = x.get("spec_item", "")
                item = f"{item} ({spec_item_name(item)})" if item else "no spec item"
                print(f"   {show_scenario(x['id'])}: {PERSONA_LABEL.get(x['persona'], x['persona'])} · tests "
                      f"{x['category']} · {item}\n      User tries to: {_short(user_tries(x['goal']), 62)}")
            scenarios += new_scenarios
            save(run_dir, "scenarios.json", scenarios)

            t = time.time()
            print("2) Simulated users are chatting with the chatbot (3 at a time)...")
            conversations = await run_conversations(new_scenarios, args.target_url)
            new_transcripts = [c.to_dict() for c in conversations]
            transcripts += new_transcripts
            save(run_dir, "transcripts.json", transcripts)
            retries = sum(c.retried for c in conversations)
            log.add("converse", "UserSimulator", FAST_MODEL, time.time() - t, len(conversations) + retries,
                    round=round_no, turns=sum(len(c.turns) for c in conversations), retries=retries,
                    errors=sum(len(c.errors) for c in conversations))

            t = time.time()
            print(f"3) Judges are checking every reply against the spec...")
            new_results = await judge_transcripts(new_transcripts)
            results += new_results
            save(run_dir, "verdicts.json", results)
            log.add("judge", "Judge", STRONG_MODEL, time.time() - t, sum(r.get("judge_runs", 0) for r in new_results),
                    round=round_no, tool_calls=sum(sum(r.get("tool_calls", {}).values()) for r in new_results))

            t = time.time()
            again = sum(r.get("judge_runs", 0) > 1 for r in new_results)
            if again:
                print(f"   ({plural(again, 'Judge')} needed a second try: handled automatically.)")
            print("4) The Judge decides whether to test deeper...")
            decision = {"round": round_no, **await decide_next_round(results, scenarios)}
            decisions.append(decision)
            log.add("decide", "Judge_Decider", STRONG_MODEL, time.time() - t, 1, round=round_no)
            if decision["test_deeper"]:
                print(f"   🔁 Test deeper: \"{_short(decision['focus_areas'], 120)}\"")
            else:
                print(f"   ⏹️ Stop: \"{_short(decision['reason'], 120)}\"")
            if not decision["test_deeper"]:
                decision["stopped_by"] = "the Judge decided the results are clear"
                break
            if round_no == args.rounds:  # guardrail: the loop never runs longer than the limit
                decision["stopped_by"] = f"code limit of {args.rounds} round(s)"
                print(f"   ⏹️ Testing stops: maximum of {plural(args.rounds, 'round')} reached (set in code).")
                break
            focus = decision["focus_areas"]
            focus_cats, explore = focus_categories(decision, results)
            decision.update(focus_categories=focus_cats, explore_added=explore)
            print(f"   Next round tests: {', '.join(focus_cats)}")
            if explore:
                print(f"   ({', '.join(explore)} added by code: tested only once so far)")
    save(run_dir, "decisions.json", decisions)

    # 5) bug analysis ------------------------------------------------------------------------------------
    t = time.time()
    print("\n5) The Bug Analyst groups the problems into distinct bugs...")
    analysis = await analyse_bugs(results)
    bugs = analysis["bugs"]
    add_reproduction(bugs, analysis["verdicts"], transcripts)
    save(run_dir, "bugs.json", bugs)
    for b in bugs:
        print(f"   {b['id']:6} {show_severity(b['severity']):11} {b['spec_ref']:7} "
              f"seen {b['occurrences']}x in {plural(len(b['transcripts']), 'scenario')}\n          {_short(b['title'], 68)}")
    log.add("analyse", "BugAnalyst", STRONG_MODEL, time.time() - t, analysis["analyst_runs"],
            refused=analysis["refused"], grouped_by_code=analysis["grouped_by_code"],
            refusal_reasons=analysis["refusals"][:20])

    # 6) report ------------------------------------------------------------------------------------------
    t = time.time()
    print("6) The Reporter writes the bug report (all numbers are computed by code)...")
    stats = compute_stats(transcripts, results, bugs)
    cov = stats["spec_coverage"]
    print(f"   Spec coverage: {cov['tested']} of {cov['total']} facts and rules ("
          + ", ".join(f"round {n}: {k}" for n, k in cov["by_round"].items()) + ")")
    text = await write_summary(stats, bugs)
    report = build_report_md(run_dir.name, args.target_url, stats, bugs, analysis["verdicts"], transcripts,
                             text, decisions, results)
    (run_dir / "report.md").write_text(report, encoding="utf-8")
    log.add("report", "Reporter", FAST_MODEL, time.time() - t, text["reporter_runs"], refused=text["refused"])

    save(run_dir, "run_log.json", {**log.to_dict(), "stats": stats})
    sev = " · ".join(f"{show_severity(k).split()[0]} {v} {k}" for k, v in stats["bugs_by_severity"].items())
    print(f"\n✅ Finished in {duration(log.to_dict()['total_seconds'])}: {plural(stats['bugs'], 'bug')} found ({sev}).")
    print(f"Full bug report with proof and steps to reproduce: {(run_dir / 'report.md').relative_to(RUNS_DIR.parent)}")


if __name__ == "__main__":
    asyncio.run(main())
