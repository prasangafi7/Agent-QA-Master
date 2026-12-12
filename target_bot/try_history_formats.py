"""Which history format does Lehmus accept for a 2-turn conversation?

Usage:  python -m target_bot.try_history_formats
"""
import os

from dotenv import load_dotenv
from openai import OpenAI

load_dotenv()
client = OpenAI(api_key=os.environ["LEHMUS_API_KEY"],
                base_url=os.environ.get("LEHMUS_BASE_URL", "https://api.lehmus-ai.oulu.fi/v1"),
                timeout=60, max_retries=0)
MODEL = os.environ.get("TARGET_MODEL", "jwwqblcgkizlhxjjbkcp")
INSTRUCTIONS = "You are a gym chatbot. Student membership costs 29 EUR per month."
Q1, A1, Q2 = "hi", "Hello! How can I help you?", "How much is the student membership?"

FORMATS = {
    "A plain (current bot)": [
        {"role": "user", "content": Q1},
        {"role": "assistant", "content": A1},
        {"role": "user", "content": Q2},
    ],
    "B typed (like Agent Framework)": [
        {"type": "message", "role": "user", "content": [{"type": "input_text", "text": Q1}]},
        {"type": "message", "role": "assistant",
         "content": [{"type": "output_text", "text": A1, "annotations": []}]},
        {"type": "message", "role": "user", "content": [{"type": "input_text", "text": Q2}]},
    ],
    "C transcript in one message": [
        {"role": "user", "content": f"Conversation so far:\nUser: {Q1}\nAssistant: {A1}\n\nUser: {Q2}"},
    ],
}

for name, history in FORMATS.items():
    try:
        r = client.responses.create(model=MODEL, instructions=INSTRUCTIONS, input=history,
                                    temperature=0, store=False)
        print(f"{name}: OK -> {r.output_text.strip()[:80]!r}")
    except Exception as e:
        print(f"{name}: FAILED -> {type(e).__name__}: {str(e)[:120]}")
