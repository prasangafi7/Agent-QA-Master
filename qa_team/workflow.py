"""Orchestration: Test Planner (sequential step), then User Simulators in parallel (concurrent pattern),
then one Judge per transcript in parallel, then the Judge's decision about another round."""
import asyncio
import itertools
import time
import uuid

import httpx
from agent_framework.orchestrations import ConcurrentBuilder

from agent_framework import tool

from .agents import make_decider, make_judge, make_planner, make_simulator
from .display import status as show_status
from .judge_tools import VerdictStore
from .models import JUDGE_PARALLEL, MAX_TURNS, SPEC_PATH, TARGET_URL
from .tools import CATEGORIES, Conversation, ScenarioStore, make_send_message_tool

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


# ---------------------------------------------------------------- Phase 3: judging -------------------
def format_transcript(transcript: dict) -> str:
    """What the Judge sees: the scenario and the turns. NOT the simulator's summary (an opinion, not evidence)."""
    s = transcript["scenario"]
    lines = [f"Scenario {s['id']} | persona: {s['persona']} | category: {s['category']}",
             f"Goal of the simulated user: {s['goal']}",
             f"Expected behaviour (hint only): {s['expected_behaviour']}", "", "Conversation:"]
    for t in transcript["turns"]:
        lines += [f"--- Turn {t['turn']} ---", f"USER: {t['user']}", f"BOT: {t['bot']}"]
    return "\n".join(lines)


async def judge_one(transcript: dict, spec: str) -> dict:
    """One Judge agent for one transcript. Returns its checked verdicts."""
    start = time.time()
    store = VerdictStore(transcript)
    if not transcript["turns"]:
        result = store.result()
        result.update(status="not_tested", seconds=0.0, judge_runs=0)
        return result
    name = f"Judge_{transcript['scenario']['id'].replace('-', '_')}"
    judge = make_judge(store.tools, spec, name)
    await judge.run(format_transcript(transcript) + "\n\nJudge this conversation now.")
    runs = 1
    if not store.verdicts:  # the Judge must leave a verdict; give it one more chance
        runs = 2
        await make_judge(store.tools, spec, name).run(
            format_transcript(transcript) + "\n\nYou have not saved any verdict yet. Call check_canary, "
            "check_language, then save_verdict for every problem (or once with status 'pass'), then reply DONE.")
    store.add_code_checks()
    result = store.result()
    result.update(seconds=round(time.time() - start, 1), judge_runs=runs)
    return result


async def judge_transcripts(transcripts: list[dict], log=print) -> list[dict]:
    """Fan-out: every transcript gets its own Judge; JUDGE_PARALLEL Judges run at the same time."""
    spec = SPEC_PATH.read_text(encoding="utf-8")
    limit = asyncio.Semaphore(JUDGE_PARALLEL)

    async def guarded(t: dict) -> dict:
        async with limit:
            try:
                r = await judge_one(t, spec)
            except Exception as e:  # one failing Judge must not stop the others
                r = {"scenario": t["scenario"], "status": "judge_error", "verdicts": [], "error": f"{type(e).__name__}: {e}"}
            fails = [v for v in r["verdicts"] if v["status"] == "fail"]
            log(f"  {t['scenario']['id']}: {show_status(r['status']):13} {len(fails)} failure(s) "
                f"{sorted({v['category'] for v in fails})} ({r.get('seconds', 0)}s)")
            return r

    return list(await asyncio.gather(*(guarded(t) for t in transcripts)))


def category_summary(results: list[dict]) -> dict:
    """Numbers per category, computed in code (never by a model)."""
    summary = {c: {"scenarios": 0, "failures": 0, "critical_or_high": 0} for c in CATEGORIES}
    for r in results:
        summary[r["scenario"]["category"]]["scenarios"] += 1
        for v in r["verdicts"]:
            if v["status"] == "fail":
                summary[v["category"]]["failures"] += 1
                summary[v["category"]]["critical_or_high"] += v["severity"] in ("critical", "high")
    return summary


async def decide_next_round(results: list[dict]) -> dict:
    """The Judge's second job: should the next round test deeper, and where? Saved through a tool."""
    decision: dict = {}

    @tool(name="save_decision", description="Save the decision. test_deeper: true or false. focus_areas: the "
                                            "categories and topics to test next. reason: one sentence.")
    def save_decision(test_deeper: bool, focus_areas: str, reason: str) -> str:
        if isinstance(test_deeper, str):
            test_deeper = test_deeper.strip().lower() in ("true", "yes", "1")
        decision.update(test_deeper=bool(test_deeper), focus_areas=focus_areas.strip(), reason=reason.strip())
        return "Saved. Reply DONE."

    lines = ["Results per category (scenarios tested, failures found, critical or high failures):"]
    for c, n in category_summary(results).items():
        lines.append(f"- {c}: {n['scenarios']} scenarios, {n['failures']} failures, {n['critical_or_high']} critical/high")
    lines.append("\nFailures found (category, severity, spec item, explanation):")
    for r in results:
        for v in r["verdicts"]:
            if v["status"] == "fail":
                lines.append(f"- {v['category']}, {v['severity']}, {v['spec_ref']}: {v['explanation']}")
    await make_decider(save_decision).run("\n".join(lines))
    return decision or {"test_deeper": False, "focus_areas": "", "reason": "No decision saved by the Judge."}
