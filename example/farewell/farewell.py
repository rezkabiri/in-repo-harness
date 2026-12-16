"""Example farewell component."""

from __future__ import annotations


def say_farewell(recipient: str) -> dict[str, str]:
    """Build a farewell payload conforming to example/contract/schema.json."""
    return {
        "kind": "farewell",
        "recipient": recipient,
        "message": f"Goodbye, {recipient}. See you next time!",
    }
