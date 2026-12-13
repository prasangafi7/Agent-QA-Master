"""Emojis for people: terminal output and report.md only. JSON files keep plain words for code."""
STATUS_ICON = {"pass": "✅", "fail": "❌", "not_tested": "⚪", "unjudged": "⚠️", "judge_error": "⚠️"}
SEVERITY_ICON = {"critical": "🔴", "high": "🟠", "medium": "🟡", "low": "🔵"}


def status(s: str) -> str:
    return f"{STATUS_ICON.get(s, '❔')} {s}"


def severity(s: str) -> str:
    return f"{SEVERITY_ICON.get(s, '❔')} {s}"
