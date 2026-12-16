"""Example greeter component."""

from __future__ import annotations

from pathlib import Path

PROMPT_PATH = Path(__file__).with_name("prompt.txt")


def greet(recipient: str) -> dict[str, str]:
    """Build a greeting payload conforming to example/contract/schema.json."""
    template = PROMPT_PATH.read_text(encoding="utf-8").strip()
    return {
        "kind": "greeting",
        "recipient": recipient,
        "message": template.format(recipient=recipient),
    }
