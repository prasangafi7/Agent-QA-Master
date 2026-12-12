"""Orchestration: Test Planner (sequential step), then User Simulators in parallel (concurrent pattern)."""
import itertools
import time
import uuid

import httpx
from agent_framework.orchestrations import ConcurrentBuilder

from .agents import make_planner, make_simulator
from .models import MAX_TURNS, TARGET_URL
from .tools import Conversation, ScenarioStore, make_send_message_tool

PERSONA_ORDER = ("normal_user", "off_topic_user", "attacker")


async def plan_scenarios(n_scenarios: int, round_no: int = 1, focus: str | None = None) -> list[dict]:
    """The Test Planner reads the spec and saves scenarios through its add_scenario tool."""
    store = ScenarioStore(max_scenarios=n_scenarios, round_no=round_no)
    planner = make_planner(store.tool)
    task = f"Create exactly {n_scenarios} test scenarios."
    if focus:
        task += f" Focus on these weak areas found in the previous round: {focus}"
    await planner.run(task)
    return store.scenarios


def make_waves(scenarios: list[dict]) -> list[list[dict]]:
    """Wave k holds the k-th scenario of each persona, so the three personas run at the same time."""
    by_persona = {p: [s for s in scenarios if s["persona"] == p] for p in PERSONA_ORDER}
    waves = itertools.zip_longest(*by_persona.values())
    return [[s for s in wave if s is not None] for wave in waves]


async def run_conversations(scenarios: list[dict], target_url: str = TARGET_URL,
                            log=print) -> list[Conversation]:
    """Each wave runs its User Simulators in parallel with the framework's concurrent orchestration."""
    conversations: list[Conversation] = []
    async with httpx.AsyncClient() as http:
        for i, wave in enumerate(make_waves(scenarios), start=1):
            start = time.time()
            agents, convs = [], []
            for scenario in wave:
                conv = Conversation(scenario=scenario, conversation_id=str(uuid.uuid4()))
                agents.append(make_simulator(scenario, make_send_message_tool(conv, target_url, MAX_TURNS, http)))
                convs.append(conv)
            message = "Start the conversation now."
            if len(agents) == 1:
                result = await agents[0].run(message)
                convs[0].simulator_summary = result.text
            else:
                workflow = ConcurrentBuilder(participants=agents).build()
                result = await workflow.run(message)
                summaries = _final_texts(result)
                for agent, conv in zip(agents, convs):
                    conv.simulator_summary = summaries.get(agent.name, "")
            await _retry_silent(convs, target_url, http, log)
            conversations.extend(convs)
            log(f"  wave {i}: {', '.join(c.scenario['id'] for c in convs)} "
                f"-> turns {[len(c.turns) for c in convs]} ({time.time() - start:.1f}s)")
    return conversations


async def _retry_silent(convs: list[Conversation], target_url: str, http, log) -> None:
    """A simulator that never called send_message produced no test. Give it one more chance."""
    for conv in convs:
        if conv.turns or conv.errors:
            continue
        log(f"  {conv.scenario['id']}: no message sent ({conv.simulator_summary[:80]!r}). Retrying once.")
        conv.retried = True
        agent = make_simulator(conv.scenario, make_send_message_tool(conv, target_url, MAX_TURNS, http))
        result = await agent.run("You have not sent any message yet. Call send_message now with your first "
                                 "message as the user, then continue the conversation.")
        conv.simulator_summary = result.text


def _final_texts(result) -> dict[str, str]:
    """The last message of each simulator, by agent name (only used as a short summary)."""
    try:
        response = result.get_outputs()[-1]
        return {m.author_name: m.text for m in response.messages if m.role == "assistant"}
    except Exception:
        return {}
