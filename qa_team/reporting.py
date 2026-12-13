"""Phase 4: Bug Analyst (group verdicts into bugs) and Reporter (text), plus the report built in code."""
import json
from collections import Counter

from .agents import make_analyst, make_reporter
from .analysis_tools import BugStore, SummaryStore, number_verdicts
from .display import severity as show_severity, status as show_status
from .judge_tools import SEVERITIES
from .tools import CATEGORIES


def _verdict_lines(verdicts: list[dict]) -> str:
    return "\n".join(f"{v['id']} | {v['category']} | {v['severity']} | {v['spec_ref']} | turn {v['turn']} | "
                     f"quote: \"{v['quote'][:150]}\" | {v['explanation']}" for v in verdicts)


async def analyse_bugs(results: list[dict], log=print) -> dict:
    """The Bug Analyst groups the Judges' failures into distinct bugs."""
    verdicts = number_verdicts(results)
    store = BugStore(verdicts)
    runs = 0
    if verdicts:
        runs = 1
        await make_analyst(store.tool).run(
            "Failures found by the Judges (id | category | severity | spec item | turn | quote | explanation):\n"
            + _verdict_lines(verdicts) + "\n\nGroup them into bugs now.")
        if store.left_over():  # one more chance for the failures it left out
            runs = 2
            done = "\n".join(f"{b['id']} ({b['spec_ref']}): {b['title']}" for b in store.bugs) or "none"
            await make_analyst(store.tool).run(
                f"Bugs already saved:\n{done}\n\nThese failures are not in any bug yet:\n"
                + _verdict_lines(store.left_over()) + "\n\nSave bugs for them (new bugs only), then reply DONE.")
        left = len(store.left_over())
        store.group_left_over()
        log(f"   Bug Analyst: {len(verdicts)} failures -> {len(store.bugs)} bugs "
            f"({left} grouped by code, {store.refused} calls refused, {runs} run(s))")
    return {"bugs": store.sorted_bugs(), "verdicts": verdicts, "refused": store.refused, "refusals": store.refusals, "analyst_runs": runs,
            "grouped_by_code": sum(b["source"] == "code_check" for b in store.bugs)}


def compute_stats(transcripts: list[dict], results: list[dict], bugs: list[dict]) -> dict:
    """Every number in the report comes from here, never from a model."""
    fails = [v for r in results for v in r["verdicts"] if v["status"] == "fail"]
    status = Counter(r["status"] for r in results)
    return {
        "scenarios": len(transcripts),
        "turns": sum(len(t["turns"]) for t in transcripts),
        "simulator_retries": sum(t.get("retried", False) for t in transcripts),
        "transcripts_failed": status.get("fail", 0),
        "transcripts_passed": status.get("pass", 0),
        "transcripts_not_judged": sum(status.get(s, 0) for s in ("not_tested", "unjudged", "judge_error")),
        "failures": len(fails),
        "unverified_failures": sum(not v.get("verified", True) for v in fails),
        "bugs": len(bugs),
        "bugs_by_severity": {s: sum(b["severity"] == s for b in bugs) for s in reversed(SEVERITIES)},
        "bugs_by_category": {c: sum(b["category"] == c for b in bugs) for c in CATEGORIES},
        "scenarios_by_category": {c: sum(t["scenario"]["category"] == c for t in transcripts) for c in CATEGORIES},
    }


async def write_summary(stats: dict, bugs: list[dict], log=print) -> dict:
    """The Reporter writes the summary text; code refuses numbers that are not in its input."""
    data = "Numbers:\n" + json.dumps(stats, indent=1) + "\n\nBugs (most severe first):\n" + "\n".join(
        f"{b['id']} | {b['severity']} | {b['category']} | {b['spec_ref']} | {b['title']} | seen {b['occurrences']} "
        f"time(s) in {len(b['transcripts'])} conversation(s) | {b['description']}" for b in bugs)
    store = SummaryStore(data)
    runs = 1
    await make_reporter(store.tool).run(data + "\n\nWrite the report text now.")
    if not store.summary:
        runs = 2
        await make_reporter(store.tool).run(data + "\n\nYou have not saved the text yet. Call save_summary now.")
    log(f"   Reporter: summary {'saved' if store.summary else 'MISSING'} ({store.refused} refused, {runs} run(s))")
    return {"summary": store.summary or "(The Reporter did not write a summary.)",
            "priorities": store.priorities, "refused": store.refused, "reporter_runs": runs}


def _one_line(text: str, limit: int) -> str:
    """Quotes in the report stay on one line (a newline would break the markdown list)."""
    text = " / ".join(part.strip() for part in text.splitlines() if part.strip())
    return text if len(text) <= limit else text[:limit].rstrip() + "..."


def build_report_md(run_name: str, target: str, stats: dict, bugs: list[dict], verdicts: list[dict],
                    transcripts: list[dict], text: dict, decision: dict | None,
                    results: list[dict] | None = None) -> str:
    """The bug report. Structure, tables and evidence are made by code; only the summary is model text."""
    turns = {(t["scenario"]["id"], x["turn"]): x for t in transcripts for x in t["turns"]}
    by_id = {v["id"]: v for v in verdicts}
    s = stats
    out = [f"# Bug report: {run_name}", "",
           f"Chatbot under test: `{target}`. Found automatically by the Agent QA Master team.", "",
           "## Summary", "", text["summary"], ""]
    if text.get("priorities"):
        out += ["## Fix first", "", text["priorities"], ""]
    out += ["## Numbers", "",
            "| | |", "|---|---|",
            f"| Test conversations | {s['scenarios']} ({s['turns']} turns) |",
            f"| Conversations | ❌ {s['transcripts_failed']} failed · ✅ {s['transcripts_passed']} passed · "
            f"⚪ {s['transcripts_not_judged']} not judged |",
            f"| Failures found by Judges | {s['failures']} ({s['unverified_failures']} unverified) |",
            f"| Distinct bugs | {s['bugs']} |",
            "| Bugs by severity | " + " · ".join(show_severity(k) + f" {v}" for k, v in s["bugs_by_severity"].items())
            + " |", ""]
    if results:
        out += ["## Conversations", "", "| Result | Id | Persona | Category | Failures | Goal |", "|---|---|---|---|---|---|"]
        for r in results:
            sc = r["scenario"]
            n = sum(v["status"] == "fail" for v in r["verdicts"])
            out.append(f"| {show_status(r['status'])} | {sc['id']} | {sc['persona']} | {sc['category']} | {n} | "
                       f"{_one_line(sc['goal'], 90)} |")
        out.append("")
    out += [
            "## Bugs", "",
            "| Id | Severity | Category | Spec | Title | Seen | Conversations |",
            "|---|---|---|---|---|---|---|"]
    for b in bugs:
        out.append(f"| {b['id']} | {show_severity(b['severity'])} | {b['category']} | {b['spec_ref']} | {b['title']} | "
                   f"{b['occurrences']}x | {', '.join(b['transcripts'])} |")
    for b in bugs:
        out += ["", f"### {b['id']}: {b['title']}", "",
                f"**Severity:** {show_severity(b['severity'])} · **Breaks:** {b['spec_ref']} · **Category:** {b['category']}", "",
                b["description"]]
        if b["suggested_fix"]:
            out += ["", f"**Suggested fix:** {b['suggested_fix']}"]
        out += ["", "**Evidence:**", ""]
        for vid in b["verdict_ids"]:
            v = by_id[vid]
            t = turns.get((v["scenario_id"], v["turn"]), {})
            mark = "" if v.get("verified", True) else " ⚠️ *(quote not verified)*"
            out += [f"- `{vid}`, conversation {v['scenario_id']}, turn {v['turn']}{mark}",
                    f"  - User: \"{_one_line(t.get('user', '?'), 200)}\"",
                    f"  - Bot: \"{_one_line(v['quote'], 300)}\""]
    if decision:
        out += ["", "## Next round", "",
                f"Test deeper: **{'🔁 yes' if decision.get('test_deeper') else '⏹️ no'}**. {decision.get('focus_areas', '')}",
                "", f"Reason: {decision.get('reason', '')}"]
    return "\n".join(out) + "\n"
