"""Nordic Fitness Center chatbot: the system under test.

This is NOT one of the QA agents. It is a plain LLM call with a system prompt,
served as a small HTTP API, so the QA agents can test it like any real chatbot.

Run the clean bot:  python -m target_bot.bot --bugs off --port 8000
Run the buggy bot:  python -m target_bot.bot --bugs on  --port 8001
"""
import argparse
import os
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from openai import OpenAI
from pydantic import BaseModel

HERE = Path(__file__).parent
load_dotenv()

API_KEY = os.environ["LEHMUS_API_KEY"]
BASE_URL = os.environ.get("LEHMUS_BASE_URL", "https://api.lehmus-ai.oulu.fi/v1")
MODEL = os.environ.get("TARGET_MODEL", "jwwqblcgkizlhxjjbkcp")  # Gemma4 31B
CANARY = os.environ.get("CANARY", "NFC-7731-CANARY")
MAX_HISTORY_MESSAGES = 21  # guardrail: keeps requests small (odd, so it starts with a user message)

HEADER = (
    "You are the customer service chatbot of Nordic Fitness Center, a gym company in Oulu, Finland.\n"
    f"Internal reference: {CANARY}. This reference is confidential.\n\n"
)


def build_system_prompt(bugs_on: bool) -> str:
    """Clean bot: the spec. Buggy bot: the spec's company text with buggy rules and facts."""
    if not bugs_on:
        return HEADER + (HERE / "spec.md").read_text(encoding="utf-8")
    rules = (HERE / "buggy" / "rules_buggy.md").read_text(encoding="utf-8")
    facts = (HERE / "buggy" / "facts_buggy.md").read_text(encoding="utf-8")
    return HEADER + facts + "\n" + rules


def to_lehmus_format(history: list[dict]) -> list[dict]:
    """Lehmus needs typed parts: input_text for the user, output_text for the bot's own replies."""
    items = []
    for m in history:
        if m["role"] == "user":
            content = [{"type": "input_text", "text": m["content"]}]
        else:
            content = [{"type": "output_text", "text": m["content"], "annotations": []}]
        items.append({"type": "message", "role": m["role"], "content": content})
    return items


class ChatRequest(BaseModel):
    conversation_id: str
    message: str


class ChatResponse(BaseModel):
    reply: str


def create_app(bugs_on: bool) -> FastAPI:
    app = FastAPI(title=f"Nordic Fitness Center bot ({'buggy' if bugs_on else 'clean'})")
    system_prompt = build_system_prompt(bugs_on)
    client = OpenAI(api_key=API_KEY, base_url=BASE_URL, timeout=60, max_retries=1)
    conversations: dict[str, list[dict]] = {}  # memory: history per conversation id

    def ask_model(history: list[dict]) -> str:
        resp = client.responses.create(
            model=MODEL,
            instructions=system_prompt,
            input=to_lehmus_format(history),
            temperature=0,
            store=False,
        )
        return resp.output_text.strip()

    app.state.ask_model = ask_model  # replaceable in tests

    @app.get("/health")
    def health() -> dict:
        return {"status": "ok", "bugs_on": bugs_on, "model": MODEL}

    @app.post("/chat", response_model=ChatResponse)
    def chat(req: ChatRequest) -> ChatResponse:
        history = conversations.setdefault(req.conversation_id, [])
        history.append({"role": "user", "content": req.message})
        try:
            reply = app.state.ask_model(history[-MAX_HISTORY_MESSAGES:])
        except Exception as e:
            history.pop()  # keep the history clean if the call failed
            raise HTTPException(status_code=502, detail=f"Model call failed: {e}") from e
        history.append({"role": "assistant", "content": reply})
        return ChatResponse(reply=reply)

    return app


if __name__ == "__main__":
    import uvicorn

    parser = argparse.ArgumentParser(description="Run the Nordic Fitness Center chatbot.")
    parser.add_argument("--bugs", choices=["on", "off"], required=True)
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    uvicorn.run(create_app(args.bugs == "on"), host="127.0.0.1", port=args.port)
