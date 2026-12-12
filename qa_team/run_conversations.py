"""Phase 2 entry point: spec -> scenarios -> conversations, saved as JSON.

Usage:  python -m qa_team.run_conversations --scenarios 9
        python -m qa_team.run_conversations --target-url http://127.0.0.1:8000   (clean bot)
"""
import argparse
import asyncio
import json
import time
from datetime import datetime

from .models import RUNS_DIR, TARGET_URL
from .workflow import plan_scenarios, run_conversations


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--scenarios", type=int, default=9)
    parser.add_argument("--target-url", default=TARGET_URL)
    args = parser.parse_args()

    run_dir = RUNS_DIR / datetime.now().strftime("%Y%m%d-%H%M%S")
    run_dir.mkdir(parents=True)
    print(f"Run folder: {run_dir}\nTarget: {args.target_url}")

    start = time.time()
    print("1) Test Planner is writing scenarios...")
    scenarios = await plan_scenarios(args.scenarios)
    (run_dir / "scenarios.json").write_text(json.dumps(scenarios, indent=2, ensure_ascii=False))
    print(f"   {len(scenarios)} scenarios ({time.time() - start:.1f}s)")
    for s in scenarios:
        print(f"   {s['id']:7} {s['persona']:15} {s['category']:13} {s['goal']}")
    if not scenarios:
        raise SystemExit("The Test Planner saved no scenarios. Check the model and try again.")

    print("2) User Simulators are talking to the chatbot...")
    conversations = await run_conversations(scenarios, args.target_url)
    data = [c.to_dict() for c in conversations]
    (run_dir / "transcripts.json").write_text(json.dumps(data, indent=2, ensure_ascii=False))

    errors = sum(len(c.errors) for c in conversations)
    print(f"Done in {time.time() - start:.1f}s: {len(conversations)} transcripts, "
          f"{sum(len(c.turns) for c in conversations)} turns, {errors} errors.")
    print(f"Saved: {run_dir / 'transcripts.json'}")


if __name__ == "__main__":
    asyncio.run(main())
