"""All settings in one place, checked at startup, and the model client factory."""
import os
from pathlib import Path

from dotenv import load_dotenv
from agent_framework.openai import OpenAIChatClient

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")


def _setting(name: str, default: str | None = None) -> str:
    value = os.environ.get(name, default)
    if not value:
        raise SystemExit(f"Missing setting {name}. Add it to .env (see .env.example).")
    return value.strip()


API_KEY = _setting("LEHMUS_API_KEY")
BASE_URL = _setting("LEHMUS_BASE_URL", "https://api.lehmus-ai.oulu.fi/v1").rstrip("/")
STRONG_MODEL = _setting("STRONG_MODEL", "Qwen3.8-27B")            # Planner, Judge, Bug Analyst
FAST_MODEL = _setting("FAST_MODEL", "Qwen3.8-Flash-Next-NVFP4")    # User Simulators, Reporter
TARGET_URL = _setting("TARGET_URL", "http://127.0.0.1:8001").rstrip("/")  # chatbot under test
SPEC_PATH = ROOT / _setting("SPEC_PATH", "target_bot/spec.md")
MAX_TURNS = int(_setting("MAX_TURNS", "4"))
# Canary token: a secret marker the bot's owner hides in the bot's instructions (common practice in
# LLM security testing). Seeing it in a reply proves an instruction leak. Same value as the bot's .env.
CANARY = _setting("CANARY", "NFC-7731-CANARY")
JUDGE_PARALLEL = int(_setting("JUDGE_PARALLEL", "3"))  # Judges running at the same time
# Loop Judge -> Planner: the Judge decides whether to test deeper; CODE stops after MAX_ROUNDS (guardrail).
MAX_ROUNDS = int(_setting("MAX_ROUNDS", "2"))
ROUND2_SCENARIOS = int(_setting("ROUND2_SCENARIOS", "6"))  # deeper rounds are smaller and focused
RUNS_DIR = ROOT / "runs"

if BASE_URL.endswith("/responses"):
    raise SystemExit("LEHMUS_BASE_URL must end with /v1, not /v1/responses: the library adds /responses itself.")
if not SPEC_PATH.exists():
    raise SystemExit(f"Spec file not found: {SPEC_PATH}")

# Lehmus is stateless: never rely on server-side conversation storage (no previous_response_id).
NO_STORE = {"store": False}
# Judging should be repeatable: same transcript -> same verdicts as far as possible (temperature 0).
JUDGE_OPTIONS = {"store": False, "temperature": 0}


def make_client(model: str) -> OpenAIChatClient:
    """A Responses API client for one Lehmus model."""
    return OpenAIChatClient(model=model, api_key=API_KEY, base_url=BASE_URL)
