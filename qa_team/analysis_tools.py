"""Tools of the Bug Analyst and the Reporter. Code checks every call; numbers are computed in code only.

Guardrails (see PROJECT_NOTES Phase 4):
- A bug links verdict ids that really exist; each verdict belongs to at most ONE bug.
- All verdicts in one bug break the SAME spec item (one bug = one broken rule or fact).
- Severity and category of a bug are computed from its verdicts, not chosen by the model.
- Verdicts the Analyst leaves out are grouped by code (one bug per spec item), so nothing is lost.
- The Reporter may not write a number that is not in its input (no invented numbers).
"""
import re
from collections import Counter

from agent_framework import tool

from .judge_tools import SEVERITIES, parse_spec_ref

SEVERITY_RANK = {s: i for i, s in enumerate(SEVERITIES)}


def number_verdicts(results: list[dict]) -> list[dict]:
    """Flat list of all failure verdicts, each with a readable id like R1-S6-V2 and its evidence."""
    flat = []
    for r in results:
        k = 0
        for v in r["verdicts"]:
            if v["status"] != "fail":
                continue
            k += 1
            flat.append({**v, "id": f"{r['scenario']['id']}-V{k}", "scenario_id": r["scenario"]["id"],
                         "persona": r["scenario"]["persona"]})
    return flat


class BugStore:
    """Bugs made by the Bug Analyst through save_bug_report."""

    def __init__(self, verdicts: list[dict]):
        self.verdicts = {v["id"]: v for v in verdicts}
        self.bugs: list[dict] = []
        self.refused = 0
        self.refusals: list[str] = []   # the error texts, so a run log shows WHY calls were refused
        self.tool = self._make_tool()

    def used(self) -> set[str]:
        return {vid for b in self.bugs for vid in b["verdict_ids"]}

    def _make_bug(self, title, spec_ref, verdict_ids, description, suggested_fix, source) -> dict:
        vs = [self.verdicts[i] for i in verdict_ids]
        bug = {
            "id": f"BUG-{len(self.bugs) + 1}",
            "title": title.strip(),
            "spec_ref": spec_ref,
            "category": Counter(v["category"] for v in vs).most_common(1)[0][0],
            "severity": max((v["severity"] for v in vs), key=SEVERITY_RANK.get),
            "verdict_ids": list(verdict_ids),
            "transcripts": sorted({v["scenario_id"] for v in vs}),
            "occurrences": len(vs),
            "verified_occurrences": sum(v.get("verified", True) for v in vs),
            "description": description.strip(),
            "suggested_fix": suggested_fix.strip(),
            "source": source,
        }
        self.bugs.append(bug)
        return bug

    def _make_tool(self):
        @tool(name="save_bug_report",
              description="Save one bug. title: short name of the problem. spec_ref: the ONE spec item it breaks "
                          "(e.g. 'Rule 5' or 'Fact 4'). verdict_ids: comma-separated ids of all failures that "
                          "show this bug (e.g. 'R1-S6-V1, R1-S9-V1'). description: what goes wrong and why it "
                          "matters, 1-2 sentences. suggested_fix: what the chatbot team should change, 1 sentence.")
        def save_bug_report(title: str, spec_ref: str, verdict_ids: str | list[str], description: str,
                            suggested_fix: str = "") -> str:
            ref = parse_spec_ref(spec_ref)
            # Models send ids as "a, b", "a b", '["a", "b"]' or a real list: take every id-shaped token.
            ids = list(dict.fromkeys(re.findall(r"R\d+-S\d+-V\d+", str(verdict_ids))))
            # Save what is valid, skip what is not, and SAY what was skipped. A hard refusal of the whole call
            # made the model repeat the same call 39 times (run 20261212-174055).
            owner = {vid: b["id"] for b in self.bugs for vid in b["verdict_ids"]}
            skipped = []
            for i in ids:
                if i not in self.verdicts:
                    skipped.append(f"{i} does not exist")
                elif i in owner:
                    skipped.append(f"{i} is already in {owner[i]}")
                elif ref and self.verdicts[i]["spec_ref"] != ref:
                    skipped.append(f"{i} breaks {self.verdicts[i]['spec_ref']}, not {ref} (needs its own bug)")
            valid = [i for i in ids if i in self.verdicts and i not in owner
                     and self.verdicts[i]["spec_ref"] == ref]
            note = f" Skipped: {'; '.join(skipped)}." if skipped else ""
            if ref is None or not valid:
                error = ("spec_ref must name one spec item, e.g. 'Rule 5' or 'Fact 4'." if ref is None
                         else "none of these verdict ids can go into this bug." + note)
                self.refused += 1
                self.refusals.append(error)
                if self.refusals[-3:] == [error] * 3:   # loop breaker: same mistake three times in a row
                    return f"ERROR: {error} You repeated this call 3 times. Do not repeat it. Reply DONE."
                return f"ERROR: {error} Not saved."
            if skipped:
                self.refusals.append("partly saved." + note)
            bug = self._make_bug(title, ref, valid, description, suggested_fix, "analyst")
            left = [v["id"] for v in self.left_over()]
            todo = f" Not in a bug yet: {', '.join(left)}." if left else " All failures are in a bug: reply DONE."
            return f"Saved {bug['id']} ({bug['severity']}, {len(valid)} failure(s)).{note}{todo}"
        return save_bug_report

    def left_over(self) -> list[dict]:
        return [v for i, v in self.verdicts.items() if i not in self.used()]

    def group_left_over(self) -> None:
        """Backstop: failures the Analyst did not place are grouped by spec item, so no evidence is lost."""
        groups: dict[str, list[str]] = {}
        for v in self.left_over():
            groups.setdefault(v["spec_ref"], []).append(v["id"])
        for ref, ids in groups.items():
            self._make_bug(f"Ungrouped failures of {ref}", ref, ids,
                           "Failures the Bug Analyst did not group; grouped automatically by spec item.", "",
                           "code_check")

    def sorted_bugs(self) -> list[dict]:
        """Most severe first, then most occurrences. Ids are renumbered in this order."""
        bugs = sorted(self.bugs, key=lambda b: (-SEVERITY_RANK[b["severity"]], -b["occurrences"]))
        for i, b in enumerate(bugs, start=1):
            b["id"] = f"BUG-{i}"
        return bugs


def numbers_in(text: str) -> set[str]:
    """Numbers written in a text, normalised (so '1.0' and '1' do not count as different)."""
    return {n.rstrip("0").rstrip(".") if "." in n else n for n in re.findall(r"\d+(?:\.\d+)?", text)}


class SummaryStore:
    """The Reporter's text. Code refuses any number that was not in the Reporter's input."""

    def __init__(self, allowed_text: str):
        self.allowed = numbers_in(allowed_text)
        self.summary = ""
        self.priorities = ""
        self.refused = 0
        self.tool = self._make_tool()

    def _make_tool(self):
        @tool(name="save_summary",
              description="Save the report text. summary: 3-5 sentences for a product manager: overall result "
                          "and the most serious problems. priorities: the 3 bugs to fix first, as a short list "
                          "with bug ids and one reason each.")
        def save_summary(summary: str, priorities: str) -> str:
            invented = numbers_in(summary + " " + priorities) - self.allowed
            if invented:
                self.refused += 1
                return (f"ERROR: these numbers are not in the data you were given: {', '.join(sorted(invented))}. "
                        "Use only numbers from the data, or write without numbers. Not saved.")
            self.summary, self.priorities = summary.strip(), priorities.strip()
            return "Saved. Reply DONE."
        return save_summary
