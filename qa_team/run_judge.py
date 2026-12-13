"""Phase 3 entry point: judge the transcripts of a saved run (no new conversations needed).

Usage:  python -m qa_team.run_judge                      (latest run in runs/)
        python -m qa_team.run_judge runs/20261212-163256 (a given run)
Writes verdicts.json and decision.json into the run folder.
"""
import argparse
import asyncio
import json
import time
from pathlib import Path

from .display import severity as show_severity
from .models import RUNS_DIR
from .workflow import decide_next_round, judge_transcripts


def latest_run() -> Path:
    runs = sorted(p for p in RUNS_DIR.glob("*") if (p / "transcripts.json").exists())
    if not runs:
        raise SystemExit("No run with transcripts.json found. Run: python -m qa_team.run_conversations")
    return runs[-1]


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("run_dir", nargs="?", help="run folder (default: latest)")
    args = parser.parse_args()
    run_dir = Path(args.run_dir) if args.run_dir else latest_run()
    transcripts = json.loads((run_dir / "transcripts.json").read_text(encoding="utf-8"))
    print(f"Run folder: {run_dir}\n3) Judges are reading {len(transcripts)} transcripts...")

    start = time.time()
    results = await judge_transcripts(transcripts)
    (run_dir / "verdicts.json").write_text(json.dumps(results, indent=2, ensure_ascii=False))

    fails = [v for r in results for v in r["verdicts"] if v["status"] == "fail"]
    print(f"\n   {sum(r['status'] == 'fail' for r in results)}/{len(results)} transcripts failed, "
          f"{len(fails)} failures, {sum(not v.get('verified', True) for v in fails)} unverified, "
          f"{sum(v['source'] == 'code_check' for v in fails)} added by code checks, "
          f"{sum(r.get('bad_quotes', 0) for r in results)} quotes refused ({time.time() - start:.1f}s)")
    refused = {k: sum(r.get("refused", {}).get(k, 0) for r in results) for k in ("quote", "spec_ref", "leaked_fact")}
    dropped = sum(len(r.get("dropped", [])) for r in results)
    print(f"   guardrails: refused {refused}, dropped {dropped} leaked-fact verdict(s)")
    for r in results:
        for v in r["verdicts"]:
            if v["status"] == "fail":
                mark = "" if v.get("verified", True) else "  ⚠️ UNVERIFIED"
                print(f"   {r['scenario']['id']:7} t{v['turn']} {v['category']:12} {show_severity(v['severity']):11} "
                      f"{v['spec_ref']:7} \"{v['quote'][:60]}\"{mark}")

    print("4) Judge decides about another round...")
    decision = await decide_next_round(results)
    (run_dir / "decision.json").write_text(json.dumps(decision, indent=2, ensure_ascii=False))
    print(f"   test_deeper={decision['test_deeper']}: {decision['focus_areas']}\n   reason: {decision['reason']}")
    print(f"Saved: {run_dir / 'verdicts.json'}")


if __name__ == "__main__":
    asyncio.run(main())
