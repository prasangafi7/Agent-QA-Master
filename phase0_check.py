"""Phase 0: check that Lehmus works, first without and then with the agent framework.

Run:  python phase0_check.py
"""
import asyncio
import os
import time

from dotenv import load_dotenv
from openai import OpenAI
from agent_framework import Agent, tool
from agent_framework.openai import OpenAIChatClient

load_dotenv()
API_KEY = os.environ["LEHMUS_API_KEY"]
BASE_URL = os.environ.get("LEHMUS_BASE_URL", "https://api.lehmus-ai.oulu.fi/v1")

# The three chat models we plan to use (API model ids from the course page).
MODELS = {
    "gpt-oss-120b": "azsydsttjnlbfjbgqnwd",
    "gemma4-26b-moe": "wnofibsjlomanbprgbdp",
    "qwen3.6-35b-a3b": "ctraxdkjuwfrlivzrhgt",
    "gemma4-31b": "jwwqblcgkizlhxjjbkcp",
    "muse-glimmer-30b": "Muse-Glimmer-30B-NVFP4",
    "qwen3.8-27b": "Qwen3.8-27B",
    "qwen3.8-flash": "Qwen3.8-Flash-Next-NVFP4",
}

# --- Step 1: a plain call, no framework -------------------------------------
def plain_call(model_id: str) -> None:
    client = OpenAI(api_key=API_KEY, base_url=BASE_URL)
    start = time.time()
    resp = client.responses.create(model=model_id, input="Say only the word: hello")
    print(f"  plain call: {resp.output_text!r}  ({time.time() - start:.1f}s)")


# --- Step 2: one agent, one tool --------------------------------------------
tool_calls = []  # the tool writes here, so we can see if it really ran


@tool(description="Return the opening hours of the gym for one day of the week.")
def get_opening_hours(day: str) -> str:
    tool_calls.append(day)
    return "10:00-18:00" if day.lower() == "sunday" else "06:00-22:00"


async def agent_call(model_id: str) -> None:
    client = OpenAIChatClient(model=model_id, api_key=API_KEY, base_url=BASE_URL)
    agent = Agent(
        client,
        instructions="You answer questions about gym opening hours. Always use the tool.",
        name="HoursAgent",
        tools=[get_opening_hours],
        default_options={"store": False},
    )
    tool_calls.clear()
    start = time.time()
    result = await agent.run("When is the gym open on Sunday?")
    print(f"  agent answer: {result.text!r}  ({time.time() - start:.1f}s)")
    print(f"  tool called: {'YES ' + str(tool_calls) if tool_calls else 'NO'}")


async def main() -> None:
    for name, model_id in MODELS.items():
        print(f"\n=== {name} ===")
        try:
            plain_call(model_id)
        except Exception as e:
            print(f"  plain call FAILED: {type(e).__name__}: {e}")
            print("  -> Is the university VPN on? Is the key in .env correct?")
            continue
        try:
            await agent_call(model_id)
        except Exception as e:
            print(f"  agent call FAILED: {type(e).__name__}: {e}")


if __name__ == "__main__":
    asyncio.run(main())
