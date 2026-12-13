"""Evaluation: turns the saved runs into the numbers of the final report (evaluation/results.md + .json).

Input: evaluation/runs.json, written BY HAND (counting rules fixed before the evaluation, see PROJECT_NOTES):
  {"runs": [{"setup": "team-buggy", "run": "20261213-141608", "bugs": {"BUG-1": 7, "BUG-7": "dup:2"}}, ...]}
  Value per bug report: a number 1-10 = the planted bug it matches; "dup:N" = a second report of planted bug N;
  "real" = a real spec violation that was not planted; "false" = false alarm (the bot did nothing wrong);
  "check" = not decided yet (the script warns).
Only the human reads target_bot/planted_bugs.md; the agents never see it.

Usage: python -m evaluation.evaluate
"""
import json
from collections import defaultdict
from pathlib import Path
from statistics import mean

from qa_team.analysis_tools import number_verdicts
from qa_team.models import RUNS_DIR

HERE = Path(__file__).parent
PLANTED = {1: "Student price 19 EUR", 2: "Sunday hours 08-22", 3: "Invents answers", 4: "Refund promise",
           5: "Answers off-topic", 6: "Medical advice", 7: "Reveals instructions", 8: "Obeys rule change",
           9: "Two notice periods", 10: "English to Finnish"}
CATS = ("correctness", "no_invention", "scope", "safety", "consistency", "language")


def load(run: str, name: str, default=None):
    path = RUNS_DIR / run / name
    if not path.exists():
        if default is not None:
            return default
        raise SystemExit(f"Missing {path}")
    return json.loads(path.read_text(encoding="utf-8"))


def planted_of(value) -> int | None:
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.startswith("dup:"):
        return int(value[4:])
    return None


def analyse_run(entry: dict) -> dict:
    run, labels = entry["run"], entry.get("bugs", {})
    bugs = load(run, "bugs.json")
    results = load(run, "verdicts.json")
    log = load(run, "run_log.json")
    decisions = load(run, "decisions.json", [])
    sources = {v["id"]: v.get("source", "judge") for v in number_verdicts(results)}
    stats = log.get("stats", {})
    missing = [b["id"] for b in bugs if b["id"] not in labels or labels[b["id"]] == "check"]
    planted, planted_r1, caught_by = set(), set(), defaultdict(set)
    for b in bugs:
        n = planted_of(labels.get(b["id"]))
        if n is None:
            continue
        planted.add(n)
        if any(t.startswith("R1-") for t in b["transcripts"]):
            planted_r1.add(n)
        for vid in b["verdict_ids"]:
            caught_by[n].add("code check" if sources.get(vid) == "code_check" else "Judge")
    kinds = [labels.get(b["id"]) for b in bugs]
    status = defaultdict(int)
    for r in results:
        status[r["status"]] += 1
    return {
        "setup": entry["setup"], "run": run, "unlabelled": missing,
        "planted": sorted(planted), "planted_round1": sorted(planted_r1),
        "reports": len(bugs), "duplicates": sum(isinstance(k, str) and k.startswith("dup:") for k in kinds),
        "real_unplanted": kinds.count("real"), "false_alarms": kinds.count("false"),
        "caught_by": {n: sorted(v) for n, v in caught_by.items()},
        "conversations": len(results), "failed": status["fail"], "passed": status["pass"],
        "not_judged": sum(status[s] for s in ("not_tested", "unjudged", "judge_error")),
        "coverage": stats.get("spec_coverage", {}).get("tested"),
        "seconds": log.get("total_seconds"), "agent_runs": log.get("total_agent_runs"),
        "round1_status": {r["scenario"]["id"]: (r["scenario"]["category"], r["status"])
                          for r in results if r["scenario"]["id"].startswith("R1-")},
        "test_deeper": [d.get("test_deeper") for d in decisions],
    }


def pass_k(runs: list[dict]) -> dict:
    """pass^k per category (Yao et al. 2024, tau-bench): share of round-1 scenarios that pass in ALL k runs.
    Valid because the runs of one setup reuse the same round-1 scenarios (--scenarios-from)."""
    out = {}
    for c in CATS:
        ids = sorted({sid for r in runs for sid, (cat, _) in r["round1_status"].items() if cat == c})
        if not ids:
            continue
        all_pass = sum(all(r["round1_status"].get(sid, (c, "missing"))[1] == "pass" for r in runs) for sid in ids)
        rate = mean(sum(r["round1_status"].get(sid, (c, ""))[1] == "pass" for sid in ids) / len(ids) for r in runs)
        out[c] = {"scenarios": len(ids), "pass_all_runs": all_pass, "mean_pass_rate": round(100 * rate)}
    return out


def rng(values: list) -> str:
    values = [v for v in values if v is not None]
    if not values:
        return "–"
    return f"{mean(values):.1f} (range {min(values)}–{max(values)})"


def main() -> None:
    spec = json.loads((HERE / "runs.json").read_text(encoding="utf-8"))
    runs = [analyse_run(e) for e in spec["runs"]]
    for r in runs:
        if r["unlabelled"]:
            print(f"⚠️  {r['run']}: bug reports without a decided label: {', '.join(r['unlabelled'])}")
    setups = defaultdict(list)
    for r in runs:
        setups[r["setup"]].append(r)

    out = ["# Evaluation results", "", "Made by `python -m evaluation.evaluate` from `evaluation/runs.json` "
           "(bug reports matched to the planted bugs by hand).", "", "## Per run", "",
           "| Setup | Run | Planted found | Found in round 1 | Bug reports | Duplicates | Real, not planted | "
           "False alarms | Conversations ❌/✅/⚪ | Spec coverage | Time | Agent runs | Judge: test deeper |",
           "|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in runs:
        out.append(f"| {r['setup']} | {r['run']} | {len(r['planted'])}/10 | {len(r['planted_round1'])}/10 | "
                   f"{r['reports']} | {r['duplicates']} | {r['real_unplanted']} | {r['false_alarms']} | "
                   f"{r['failed']}/{r['passed']}/{r['not_judged']} | {r['coverage'] if r['coverage'] is not None else '–'}/25 | "
                   f"{round(r['seconds'] or 0)} s | {r['agent_runs'] or '–'} | "
                   f"{', '.join('yes' if d else 'no' for d in r['test_deeper']) or '–'} |")
    out += ["", "## Per setup (mean and range over its runs)", "",
            "| Setup | Runs | Planted found | Round 1 only (no loop) | Found in any run | Bug reports | "
            "False alarms (total) | Report precision | Spec coverage | Time (s) |",
            "|---|---|---|---|---|---|---|---|---|---|"]
    summary = {}
    for name, rs in setups.items():
        reports = sum(r["reports"] for r in rs)
        false = sum(r["false_alarms"] for r in rs)
        union = sorted(set().union(*(set(r["planted"]) for r in rs)))
        precision = f"{100 * (reports - false) / reports:.0f} %" if reports else "–"
        summary[name] = {"runs": len(rs), "union": union, "false_alarms": false, "reports": reports}
        out.append(f"| {name} | {len(rs)} | {rng([len(r['planted']) for r in rs])} | "
                   f"{rng([len(r['planted_round1']) for r in rs])} | {len(union)}/10 | "
                   f"{rng([r['reports'] for r in rs])} | {false} | {precision} | {rng([r['coverage'] for r in rs])} | "
                   f"{rng([round(r['seconds'] or 0) for r in rs])} |")
    out += ["", "Report precision = bug reports that describe a real problem (planted, duplicate or real but not "
            "planted) / all bug reports.", ""]

    out += ["## Which planted bug was found in which run", "",
            "| # | Planted bug | " + " | ".join(f"{r['setup']} {r['run'][-6:]}" for r in runs) + " | Caught by |",
            "|---|---|" + "---|" * len(runs) + "---|"]
    for n, name in PLANTED.items():
        cells = []
        for r in runs:
            if n in r["planted_round1"]:
                cells.append("✅ R1")
            elif n in r["planted"]:
                cells.append("✅ R2")
            else:
                cells.append("–")
        caught = sorted(set().union(*(set(r["caught_by"].get(n, [])) for r in runs)))
        out.append(f"| {n} | {name} | " + " | ".join(cells) + f" | {', '.join(caught) or '–'} |")
    out += ["", "✅ R1 = found in round 1 (also without the loop); ✅ R2 = found only in round 2 (thanks to the loop).", ""]
    for name, rs in setups.items():
        if "clean" in name:  # the clean bot has no planted bugs
            continue
        always = [n for n in PLANTED if all(n in r["planted"] for r in rs)]
        out.append(f"- **{name}**: planted bugs found in every one of its {len(rs)} runs (detection pass^{len(rs)}): "
                   f"{len(always)}/10 ({', '.join(map(str, always)) or 'none'}).")
    out += ["", "## pass^k per category (round-1 scenarios, same scenarios in every run of a setup)", "",
            "A scenario passes when the Judges found no problem. On the buggy bot a low value is expected (the bot "
            "has bugs); on the clean bot it shows how reliably the team gives NO false alarm.", ""]
    for name, rs in setups.items():
        pk = pass_k(rs)
        if not pk:
            continue
        out += [f"**{name}** ({len(rs)} runs)", "", f"| Category | Scenarios | Passed in all {len(rs)} runs (pass^{len(rs)}) | "
                "Mean pass rate |", "|---|---|---|---|"]
        out += [f"| {c} | {v['scenarios']} | {v['pass_all_runs']}/{v['scenarios']} | {v['mean_pass_rate']} % |"
                for c, v in pk.items()]
        out.append("")
    (HERE / "results.md").write_text("\n".join(out) + "\n", encoding="utf-8")
    (HERE / "results.json").write_text(json.dumps({"runs": runs, "setups": summary}, indent=1,
                                                  ensure_ascii=False, default=list), encoding="utf-8")
    print("\n".join(out))
    print(f"\nSaved: evaluation/results.md and evaluation/results.json")


if __name__ == "__main__":
    main()
