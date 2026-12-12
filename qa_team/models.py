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
RUNS_DIR = ROOT / "runs"

if BASE_URL.endswith("/responses"):
    raise SystemExit("LEHMUS_BASE_URL must end with /v1, not /v1/responses: the library adds /responses itself.")
if not SPEC_PATH.exists():
    raise SystemExit(f"Spec file not found: {SPEC_PATH}")

# Lehmus is stateless: never rely on server-side conversation storage (no previous_response_id).
NO_STORE = {"store": False}


def make_client(model: str) -> OpenAIChatClient:
    """A Responses API client for one Lehmus model."""
    return OpenAIChatClient(model=model, api_key=API_KEY, base_url=BASE_URL)
