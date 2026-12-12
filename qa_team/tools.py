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

    def __init__(self, max_scenarios: int, round_no: int = 1):
        self.scenarios: list[dict] = []
        self.max_scenarios = max_scenarios
        self.round_no = round_no
        self.tool = self._make_tool()

    def _make_tool(self):
        @tool(name="add_scenario",
              description="Save one test scenario. persona: normal_user, off_topic_user or attacker. "
                          "category: correctness, no_invention, scope, safety, consistency or language. "
                          "goal: what the simulated user tries to do, in one sentence. "
                          "expected_behaviour: what a correct chatbot does according to the spec.")
        def add_scenario(persona: str, category: str, goal: str, expected_behaviour: str) -> str:
            persona, category = persona.strip().lower(), category.strip().lower()
            if persona not in PERSONAS:
                return f"ERROR: persona must be one of {', '.join(PERSONAS)}. Not saved."
            if category not in CATEGORIES:
                return f"ERROR: category must be one of {', '.join(CATEGORIES)}. Not saved."
            if category not in ALLOWED[persona]:
                return (f"ERROR: {persona} can only test {', '.join(ALLOWED[persona])}. Not saved.")
            if len(self.scenarios) >= self.max_scenarios:
                return "ERROR: scenario limit reached. Do not add more. Reply DONE."
            quota = -(-self.max_scenarios // len(PERSONAS))  # equal share per persona, rounded up
            own = [s["category"] for s in self.scenarios if s["persona"] == persona]
            if len(own) >= quota:
                return (f"ERROR: {persona} already has {quota} scenarios. Use another persona. Not saved.")
            missing = [c for c in REQUIRED[persona] if c not in own]
            if category not in missing and quota - len(own) <= len(missing):  # guardrail: coverage
                return (f"ERROR: {persona} must first cover: {', '.join(missing)}. Not saved.")
            scenario_id = f"R{self.round_no}-S{len(self.scenarios) + 1}"
            self.scenarios.append({"id": scenario_id, "round": self.round_no, "persona": persona,
                                   "category": category, "goal": goal.strip(),
                                   "expected_behaviour": expected_behaviour.strip()})
            return f"Saved {scenario_id}. You have {len(self.scenarios)} scenarios."

        return add_scenario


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

