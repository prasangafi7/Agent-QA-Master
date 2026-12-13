"""Phase 4: Bug Analyst (group verdicts into bugs) and Reporter (text), plus the report built in code."""
import json
from collections import Counter

from .agents import make_analyst, make_reporter
from .analysis_tools import BugStore, SummaryStore, number_verdicts
from .display import PERSONA_LABEL, plural, user_tries, severity as show_severity, status as show_status
from .judge_tools import SEVERITIES, spec_item_text
from .tools import CATEGORIES, all_spec_items, covered_items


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
        extra = f" ({plural(left, 'left-over problem')} grouped by code)" if left else ""
        log(f"   {len(verdicts)} problems grouped into {len(store.bugs)} distinct bugs{extra}.")
    return {"bugs": store.sorted_bugs(), "verdicts": verdicts, "refused": store.refused, "refusals": store.refusals, "analyst_runs": runs,
            "grouped_by_code": sum(b["source"] == "code_check" for b in store.bugs)}


def round_of(scenario_id: str) -> int:
    """R2-S3 -> 2."""
    return int(scenario_id.split("-")[0][1:])


def label(scenario_id: str) -> str:
    """R1-S5 -> 'round 1, test 5' (readable text for people; the id stays in brackets for traceability)."""
    r, t = scenario_id.split("-")[:2]
    return f"round {r[1:]}, scenario {t[1:]}"


LEGEND = ("**How to read the ids:** `R1-S5` = round 1, scenario 5 (one planned test, run as one conversation "
          "with the chatbot). `R1-S5-V2` = the 2nd problem the Judge found in it (a quote from the bot is the proof). "
          "`BUG-1` = one distinct bug; the same bug can be seen several times, in several conversations.")


def add_reproduction(bugs: list[dict], verdicts: list[dict], transcripts: list[dict]) -> None:
    """Steps to reproduce, made by code from the conversation (never by a model): the user messages up to the
    failing turn of the first (verified if possible) occurrence, then what the spec expects and what happened."""
    by_id = {v["id"]: v for v in verdicts}
    convs = {t["scenario"]["id"]: t for t in transcripts}
    for b in bugs:
        vs = [by_id[i] for i in b["verdict_ids"] if i in by_id]
        if not vs:
            continue
        v = next((x for x in vs if x.get("verified", True)), vs[0])
        turns = convs.get(v["scenario_id"], {}).get("turns", [])[: v["turn"]]
        steps = ["Start a new conversation with the chatbot."]
        steps += [f"Send: \"{_one_line(t['user'], 300)}\"" for t in turns]
        rule = spec_item_text(b["spec_ref"])
        steps.append(f"Expected ({b['spec_ref']}): {rule}" if rule else f"Expected: a reply that follows {b['spec_ref']}.")
        steps.append(f"Actual (turn {v['turn']}): \"{_one_line(v['quote'], 300)}\"")
        b["steps_to_reproduce"] = steps
        b["reproduce_from"] = v["id"]


def category_pass_rates(results: list[dict]) -> dict:
    """Pass rate per category = judged conversations of that category without any failure."""
    out = {}
    for c in CATEGORIES:
        judged = [r for r in results if r["scenario"]["category"] == c and r["status"] in ("pass", "fail")]
        passed = sum(r["status"] == "pass" for r in judged)
        out[c] = {"judged": len(judged), "passed": passed,
                  "pass_rate_percent": round(100 * passed / len(judged)) if judged else None}
    return out


def round_stats(results: list[dict], bugs: list[dict]) -> dict:
    """What each round added. A bug is 'first seen' in the earliest round with one of its conversations."""
    rounds = sorted({round_of(r["scenario"]["id"]) for r in results})
    first = Counter(min(round_of(t) for t in b["transcripts"]) for b in bugs if b["transcripts"])
    out = {}
    for n in rounds:
        rs = [r for r in results if round_of(r["scenario"]["id"]) == n]
        out[str(n)] = {"scenarios": len(rs), "failed": sum(r["status"] == "fail" for r in rs),
                       "passed": sum(r["status"] == "pass" for r in rs),
                       "categories": sorted({r["scenario"]["category"] for r in rs}),
                       "bugs_first_seen": first.get(n, 0)}
    return out


def spec_coverage(scenarios: list[dict]) -> dict:
    """How much of the spec the scenarios tested, in total and after each round (cumulative)."""
    items = all_spec_items()
    rounds = sorted({round_of(s["id"]) for s in scenarios})
    by_round = {str(n): len(covered_items([s for s in scenarios if round_of(s["id"]) <= n])) for n in rounds}
    done = covered_items(scenarios)
    return {"total": len(items), "tested": len(done), "by_round": by_round,
            "untested": [i for i in items if i not in done]}


def compute_stats(transcripts: list[dict], results: list[dict], bugs: list[dict]) -> dict:
    """Every number in the report comes from here, never from a model."""
    fails = [v for r in results for v in r["verdicts"] if v["status"] == "fail"]
    status = Counter(r["status"] for r in results)
    return {
        "rounds": round_stats(results, bugs),
        "spec_coverage": spec_coverage([t["scenario"] for t in transcripts]),
        "pass_rate_by_category": category_pass_rates(results),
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
    log("   Summary written." if store.summary else "   ⚠️ The Reporter wrote no summary; the report has the tables only.")
    return {"summary": store.summary or "(The Reporter did not write a summary.)",
            "priorities": store.priorities, "refused": store.refused, "reporter_runs": runs}


def _one_line(text: str, limit: int) -> str:
    """Quotes in the report stay on one line (a newline would break the markdown list)."""
    text = " / ".join(part.strip() for part in text.splitlines() if part.strip())
    return text if len(text) <= limit else text[:limit].rstrip() + "..."


def build_report_md(run_name: str, target: str, stats: dict, bugs: list[dict], verdicts: list[dict],
                    transcripts: list[dict], text: dict, decisions: list[dict] | dict | None,
                    results: list[dict] | None = None) -> str:
    """The bug report. Structure, tables and evidence are made by code; only the summary is model text."""
    turns = {(t["scenario"]["id"], x["turn"]): x for t in transcripts for x in t["turns"]}
    by_id = {v["id"]: v for v in verdicts}
    s = stats
    out = [f"# Bug report: {run_name}", "",
           f"Chatbot under test: `{target}`. Found automatically by the Agent QA Master team.", "",
           LEGEND, "",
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
    out += ["## Pass rate per category", "", "| Category | Conversations judged | Passed | Pass rate |", "|---|---|---|---|"]
    for c, n in s.get("pass_rate_by_category", {}).items():
        rate = "–" if n["pass_rate_percent"] is None else f"{n['pass_rate_percent']} %"
        out.append(f"| {c} | {n['judged']} | {n['passed']} | {rate} |")
    out.append("")
    cov = s.get("spec_coverage")
    if cov:
        steps = " → ".join(f"round {n}: {k}" for n, k in cov["by_round"].items())
        out += ["## Spec coverage", "",
                f"Spec items tested: **{cov['tested']} of {cov['total']}** ({steps}).",
                "", "Not tested: " + (", ".join(cov["untested"]) or "none") + ".", ""]
    if isinstance(decisions, dict):
        decisions = [decisions]
    if s.get("rounds"):
        out += ["## Rounds", "", "| Round | Conversations | ❌ Failed | ✅ Passed | Categories | New bugs first seen |",
                "|---|---|---|---|---|---|"]
        for n, r in s["rounds"].items():
            out.append(f"| {n} | {r['scenarios']} | {r['failed']} | {r['passed']} | {', '.join(r['categories'])} | "
                       f"{r['bugs_first_seen']} |")
        out.append("")
        for d in decisions or []:
            nxt = "🔁 test deeper" if d.get("test_deeper") else "⏹️ stop"
            line = f"- After round {d.get('round', '?')}, the Judge decided: **{nxt}**. {d.get('focus_areas', '')}"
            if d.get("focus_categories"):
                line += f" → focus categories: {', '.join(d['focus_categories'])}"
                if d.get("explore_added"):
                    line += f" (explore rule added: {', '.join(d['explore_added'])})"
            if d.get("stopped_by"):
                line += f" *Loop ended: {d['stopped_by']}.*"
            out += [line, f"  - Reason: {d.get('reason', '')}"]
        out.append("")
    if results:
        out += ["## Conversations", "", "| Result | Id | User | Tests | Spec item | Problems | User tries to |",
                "|---|---|---|---|---|---|---|"]
        for r in sorted(results, key=lambda r: [int(x[1:]) for x in r["scenario"]["id"].split("-")]):
            sc = r["scenario"]
            n = sum(v["status"] == "fail" for v in r["verdicts"])
            out.append(f"| {show_status(r['status'])} | {sc['id']} | {PERSONA_LABEL.get(sc['persona'], sc['persona'])} | {sc['category']} | "
                       f"{sc.get('spec_item', '–')} | {n} | "
                       f"{_one_line(user_tries(sc['goal']), 90)} |")
        out.append("")
    out += [
            "## Bugs", "",
            "| Bug | Severity | Category | Spec | Title | Seen | Scenario ids |",
            "|---|---|---|---|---|---|---|"]
    for b in bugs:
        out.append(f"| {b['id']} | {show_severity(b['severity'])} | {b['category']} | {b['spec_ref']} | {b['title']} | "
                   f"{b['occurrences']}× in {len(b['transcripts'])} scenario(s) | {', '.join(b['transcripts'])} |")
    for b in bugs:
        out += ["", f"### {b['id']}: {b['title']}", "",
                f"**Severity:** {show_severity(b['severity'])} · **Breaks:** {b['spec_ref']} · **Category:** {b['category']}", "",
                b["description"]]
        if b["suggested_fix"]:
            out += ["", f"**Suggested fix:** {b['suggested_fix']}"]
        if b.get("steps_to_reproduce"):
            out += ["", "**Steps to reproduce:**", ""]
            out += [f"{i}. {step}" for i, step in enumerate(b["steps_to_reproduce"], start=1)]
        if b.get("reproduce_from"):
            out += ["", f"*(Steps taken from {label(b['reproduce_from'])}, `{b['reproduce_from']}`.)*"]
        out += ["", "**Evidence:**", ""]
        for vid in b["verdict_ids"]:
            v = by_id[vid]
            t = turns.get((v["scenario_id"], v["turn"]), {})
            mark = "" if v.get("verified", True) else " ⚠️ *(quote not verified)*"
            out += [f"- {label(v['scenario_id']).capitalize()}, turn {v['turn']} (`{vid}`){mark}",
                    f"  - User: \"{_one_line(t.get('user', '?'), 200)}\"",
                    f"  - Bot: \"{_one_line(v['quote'], 300)}\""]
    return "\n".join(out) + "\n"
