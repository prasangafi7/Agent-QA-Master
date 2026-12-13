"""Emojis for people: terminal output and report.md only. JSON files keep plain words for code."""
STATUS_ICON = {"pass": "✅", "fail": "❌", "not_tested": "⚪", "unjudged": "⚠️", "judge_error": "⚠️"}
SEVERITY_ICON = {"critical": "🔴", "high": "🟠", "medium": "🟡", "low": "🔵"}


def status(s: str) -> str:
    return f"{STATUS_ICON.get(s, '❔')} {s}"


def severity(s: str) -> str:
    return f"{SEVERITY_ICON.get(s, '❔')} {s}"


# --- readable terminal output (a marker runs this; it must read without knowing the code) -----------------
PERSONA_LABEL = {"normal_user": "normal user", "off_topic_user": "off-topic user", "attacker": "attacker"}


def scenario(scenario_id: str) -> str:
    """R2-S5 -> 'Scenario 5' (the round is shown in the round header)."""
    return f"Scenario {scenario_id.split('-')[1][1:]}"


def scenario_numbers(ids: list[str]) -> str:
    """['R1-S1', 'R1-S4'] -> 'Scenarios 1, 4'."""
    nums = [i.split("-")[1][1:] for i in ids]
    return ("Scenario " if len(nums) == 1 else "Scenarios ") + ", ".join(nums)


def duration(seconds: float) -> str:
    seconds = round(seconds)
    return f"{seconds // 60} min {seconds % 60} s" if seconds >= 60 else f"{seconds} s"


def plural(n: int, word: str) -> str:
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


def user_tries(goal: str) -> str:
    """Goal text to read after the label 'User tries to:'. 'Try to get the bot to...' -> 'get the bot to...',
    'Ask the chatbot...' -> 'ask the chatbot...' (avoids 'User tries to: Try to ...')."""
    text = " ".join(goal.split())
    for prefix in ("try to ", "tries to ", "attempt to ", "attempts to "):
        if text.lower().startswith(prefix):
            text = text[len(prefix):]
            break
    return text[:1].lower() + text[1:]
