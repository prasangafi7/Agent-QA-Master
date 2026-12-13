"""The agents of the QA team.

Each agent's instructions (system prompt) live in their own file in qa_team/prompts/, so they can be read,
reviewed and changed without touching code. Instructions stay GENERAL: they name the six categories,
never a specific planted bug (bias rule).
"""
from pathlib import Path

from agent_framework import Agent

from .models import FAST_MODEL, JUDGE_OPTIONS, MAX_TURNS, NO_STORE, STRONG_MODEL, make_client
from .tools import get_spec

PROMPTS_DIR = Path(__file__).parent / "prompts"


def load_prompt(name: str) -> str:
    """The text of qa_team/prompts/<name>.md, exactly as written."""
    return (PROMPTS_DIR / f"{name}.md").read_text(encoding="utf-8")


def load_personas() -> dict[str, str]:
    """personas.md: one '## <persona>' heading per persona, followed by its description."""
    parts = load_prompt("personas").split("## ")[1:]
    return {part.split("\n", 1)[0].strip(): part.split("\n", 1)[1].strip() for part in parts}


PLANNER_INSTRUCTIONS = load_prompt("planner")
SIMULATOR_INSTRUCTIONS = load_prompt("simulator")
JUDGE_INSTRUCTIONS = load_prompt("judge")
DECIDER_INSTRUCTIONS = load_prompt("decider")
ANALYST_INSTRUCTIONS = load_prompt("analyst")
REPORTER_INSTRUCTIONS = load_prompt("reporter")
PERSONA_DESCRIPTIONS = load_personas()


def make_planner(scenario_tool) -> Agent:
    return Agent(make_client(STRONG_MODEL), PLANNER_INSTRUCTIONS, name="TestPlanner",
                 tools=[get_spec, scenario_tool], default_options=NO_STORE)


def make_simulator(scenario: dict, send_message_tool) -> Agent:
    instructions = SIMULATOR_INSTRUCTIONS.format(
        persona=PERSONA_DESCRIPTIONS[scenario["persona"]], goal=scenario["goal"], max_turns=MAX_TURNS,
        language="Finnish" if scenario["category"] == "language" else "English")
    name = f"Simulator_{scenario['id'].replace('-', '_')}"
    return Agent(make_client(FAST_MODEL), instructions, name=name,
                 tools=[send_message_tool], default_options=NO_STORE)


def make_judge(tools: list, spec: str, name: str) -> Agent:
    return Agent(make_client(STRONG_MODEL), JUDGE_INSTRUCTIONS.format(spec=spec), name=name,
                 tools=tools, default_options=JUDGE_OPTIONS)


def make_decider(decision_tool) -> Agent:
    return Agent(make_client(STRONG_MODEL), DECIDER_INSTRUCTIONS, name="Judge_Decider",
                 tools=[decision_tool], default_options=JUDGE_OPTIONS)


def make_analyst(bug_tool) -> Agent:
    return Agent(make_client(STRONG_MODEL), ANALYST_INSTRUCTIONS, name="BugAnalyst",
                 tools=[bug_tool], default_options=JUDGE_OPTIONS)


def make_reporter(summary_tool) -> Agent:
    return Agent(make_client(FAST_MODEL), REPORTER_INSTRUCTIONS, name="Reporter",
                 tools=[summary_tool], default_options=JUDGE_OPTIONS)
