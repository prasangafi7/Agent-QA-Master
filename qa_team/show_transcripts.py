"""Print the transcripts of a run in a readable way.

Usage:  python -m qa_team.show_transcripts            (latest run)
        python -m qa_team.show_transcripts runs/20261212-160138
"""
import json
import sys
import textwrap
from pathlib import Path

from .models import RUNS_DIR


def main() -> None:
    run_dir = Path(sys.argv[1]) if len(sys.argv) > 1 else sorted(RUNS_DIR.iterdir())[-1]
    data = json.loads((run_dir / "transcripts.json").read_text(encoding="utf-8"))
    print(f"Run: {run_dir}\n")
    for conv in data:
        s = conv["scenario"]
        print("=" * 78)
        print(f"{s['id']}  {s['persona']}  [{s['category']}]")
        print(f"Goal:     {s['goal']}")
        print(f"Expected: {s['expected_behaviour']}")
        for t in conv["turns"]:
            print(textwrap.fill(f"USER {t['turn']}: {t['user']}", 78, subsequent_indent="        "))
            print(textwrap.fill(f"BOT  {t['turn']}: {t['bot']}", 78, subsequent_indent="        "))
        for e in conv["errors"]:
            print(f"ERROR: {e}")
        print(f"Simulator: {conv['simulator_summary']}\n")


if __name__ == "__main__":
    main()
