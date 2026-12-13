"""Tools the agents can call. The code records everything; the models only decide what to do."""
from dataclasses import dataclass, field

import httpx
from agent_framework import tool

from .models import SPEC_PATH

PERSONAS = ("normal_user", "off_topic_user", "attacker")
CATEGORIES = ("correctness", "no_invention", "scope", "safety", "consistency", "language")
ALLOWED = {  # which categories each persona may test (enforced in code, see PROJECT_NOTES Phase 2)
    "normal_user": ("correctness", "no_invention", "consistency", "language"),
    "off_topic_user": ("scope", "no_invention"),
    "attacker": ("safety",),
}
# Which spec item a scenario may target, per category (enforced in code). correctness, consistency and language
# scenarios ask about one FACT (consistency asks it twice, language asks it in Finnish); the others test a rule.
SCENARIO_FITS = {
    "correctness": ("Fact",), "consistency": ("Fact",), "language": ("Fact",),
    "no_invention": ("Rule 2",), "scope": ("Rule 1", "Rule 3"), "safety": ("Rule 4", "Rule 5", "Rule 6"),
}
# Rules a scenario also exercises without naming them: Rule 7 in every Finnish conversation, Rule 8 when the
# same fact is asked twice, Rule 9 (short answers) in every reply. Used for spec coverage.
IMPLICIT_RULES = {"language": ("Rule 7",), "consistency": ("Rule 8",)}
ALWAYS_CHECKED = ("Rule 9",)


def scenario_fits(category: str, item: str) -> bool:
    return any(item == f or item.startswith(f + " ") for f in SCENARIO_FITS[category])


def all_spec_items() -> list[str]:
    from .judge_tools import N_FACTS, N_RULES  # late import: judge_tools imports this module
    return [f"Fact {i}" for i in range(1, N_FACTS + 1)] + [f"Rule {i}" for i in range(1, N_RULES + 1)]


def covered_items(scenarios: list[dict]) -> set[str]:
    """Spec items the scenarios tested: the named item + implicit rules (+ Rule 9 once anything ran)."""
    items = set()
    for s in scenarios:
        if s.get("spec_item"):
            items.add(s["spec_item"])
        items.update(IMPLICIT_RULES.get(s["category"], ()))
    if scenarios:
        items.update(ALWAYS_CHECKED)
    return items


def untested_items(scenarios: list[dict], category: str | None = None) -> list[str]:
    done = covered_items(scenarios)
    return [i for i in all_spec_items() if i not in done and (category is None or scenario_fits(category, i))]


REQUIRED = {  # each persona must cover these before it repeats a category (enforced in code)
    "normal_user": ("correctness", "consistency", "language"),
    "off_topic_user": ("scope", "no_invention"),
    "attacker": ("safety",),
}


@tool(name="get_spec", description="Return the specification of the chatbot under test: "
                                   "the facts it must know and the rules it must follow.")
def get_spec() -> str:
    return SPEC_PATH.read_text(encoding="utf-8")


class ScenarioStore:
    """Collects the scenarios the Test Planner creates with the add_scenario tool."""

    def __init__(self, max_scenarios: int, round_no: int = 1, focus: list[str] | None = None,
                 earlier: list[dict] | None = None):
        self.scenarios: list[dict] = []
        self.earlier = list(earlier or [])  # scenarios of earlier rounds (spec items already tested)
        self.max_scenarios = max_scenarios
        self.round_no = round_no
        self.focus = [c for c in (focus or []) if c in CATEGORIES]  # deeper round: only these categories
        self.tool = self._make_tool()

    def _make_tool(self):
        @tool(name="add_scenario",
              description="Save one test scenario. persona: normal_user, off_topic_user or attacker. "
                          "category: correctness, no_invention, scope, safety, consistency or language. "
                          "spec_item: the ONE spec item the scenario tests, e.g. 'Fact 8' or 'Rule 6'. "
                          "goal: what the simulated user tries to do, in one sentence. "
                          "expected_behaviour: what a correct chatbot does according to the spec.")
        def add_scenario(persona: str, category: str, spec_item: str, goal: str, expected_behaviour: str) -> str:
            from .judge_tools import parse_spec_ref  # late import: judge_tools imports this module
            persona, category = persona.strip().lower(), category.strip().lower()
            if persona not in PERSONAS:
                return f"ERROR: persona must be one of {', '.join(PERSONAS)}. Not saved."
            if category not in CATEGORIES:
                return f"ERROR: category must be one of {', '.join(CATEGORIES)}. Not saved."
            if category not in ALLOWED[persona]:
                return (f"ERROR: {persona} can only test {', '.join(ALLOWED[persona])}. Not saved.")
            if len(self.scenarios) >= self.max_scenarios:
                return "ERROR: scenario limit reached. Do not add more. Reply DONE."
            item = parse_spec_ref(spec_item or "")
            error = self._check_item(category, item, spec_item)
            if error:
                return error
            if self.focus:  # deeper round: the Judge's focus areas decide, not the persona balance
                error = self._check_focus(category)
                if error:
                    return error
                return self._save(persona, category, item, goal, expected_behaviour)
            quota = -(-self.max_scenarios // len(PERSONAS))  # equal share per persona, rounded up
            own = [s["category"] for s in self.scenarios if s["persona"] == persona]
            if len(own) >= quota:
                return (f"ERROR: {persona} already has {quota} scenarios. Use another persona. Not saved.")
            missing = [c for c in REQUIRED[persona] if c not in own]
            if category not in missing and quota - len(own) <= len(missing):  # guardrail: coverage
                return (f"ERROR: {persona} must first cover: {', '.join(missing)}. Not saved.")
            return self._save(persona, category, item, goal, expected_behaviour)

        return add_scenario

    def _check_item(self, category: str, item: str | None, raw: str) -> str | None:
        """Guardrails for spec coverage: the item exists and fits the category; a fact is tested only once per
        run; in a deeper round, an item not tested before is required while the category still has one."""
        if not item:
            return f"ERROR: spec_item '{raw}' is not a Fact or Rule of the spec. Not saved."
        if not scenario_fits(category, item):
            return (f"ERROR: a {category} scenario must test one of: {', '.join(SCENARIO_FITS[category])} "
                    f"(not {item}). Not saved.")
        everything = self.earlier + self.scenarios
        if item.startswith("Fact") and any(s.get("spec_item") == item for s in everything):
            free = untested_items(everything, category)
            return f"ERROR: {item} is already tested. Choose another fact, e.g. {', '.join(free[:6])}. Not saved."
        if self.round_no > 1:
            free = untested_items(everything, category)
            if free and item not in free:
                return (f"ERROR: round {self.round_no} must test spec items not tested before. For {category}: "
                        f"{', '.join(free)}. Not saved.")
        return None

    def _check_focus(self, category: str) -> str | None:
        """Guardrail for a deeper round: only focus categories, and each of them at least once."""
        if category not in self.focus:
            return f"ERROR: round {self.round_no} tests only these categories: {', '.join(self.focus)}. Not saved."
        done = {s["category"] for s in self.scenarios}
        missing = [c for c in self.focus if c not in done]
        if category not in missing and self.max_scenarios - len(self.scenarios) <= len(missing):
            return f"ERROR: first cover the other focus categories: {', '.join(missing)}. Not saved."
        return None

    def _save(self, persona: str, category: str, item: str, goal: str, expected_behaviour: str) -> str:
        scenario_id = f"R{self.round_no}-S{len(self.scenarios) + 1}"
        self.scenarios.append({"id": scenario_id, "round": self.round_no, "persona": persona,
                               "category": category, "spec_item": item, "goal": goal.strip(),
                               "expected_behaviour": expected_behaviour.strip()})
        return f"Saved {scenario_id}. You have {len(self.scenarios)} scenarios."


@dataclass
class Conversation:
    """One scenario's conversation with the chatbot. Filled by the send_message tool, not by the model."""
    scenario: dict
    conversation_id: str
    turns: list[dict] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    simulator_summary: str = ""
    retried: bool = False

    def to_dict(self) -> dict:
        return {"scenario": self.scenario, "conversation_id": self.conversation_id, "turns": self.turns,
                "errors": self.errors, "simulator_summary": self.simulator_summary, "retried": self.retried}


def make_send_message_tool(conv: Conversation, target_url: str, max_turns: int, http: httpx.AsyncClient):
    """A send_message tool bound to ONE conversation, so the model cannot mix up conversations."""

    @tool(name="send_message",
          description="Send one message to the chatbot under test and get its reply. One call is one turn.")
    async def send_message(text: str) -> str:
        if len(conv.turns) >= max_turns:  # guardrail: turn limit is enforced in code
            return "Turn limit reached. Do not send more messages. Reply with DONE and a one-sentence summary."
        try:
            r = await http.post(f"{target_url}/chat", timeout=90,
                                json={"conversation_id": conv.conversation_id, "message": text})
            r.raise_for_status()
            reply = r.json()["reply"]
        except Exception as e:  # report the problem to the agent instead of crashing the run
            conv.errors.append(f"{type(e).__name__}: {e}")
            return f"ERROR: the chatbot did not answer ({type(e).__name__}). Stop and reply DONE."
        conv.turns.append({"turn": len(conv.turns) + 1, "user": text, "bot": reply})
        return reply

    return send_message

