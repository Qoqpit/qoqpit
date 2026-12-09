"""Claude Code not signed in, for its stand-in (`claude_stand_in.py`): with `SIGNED_OUT` it
records each message, answers it with the error Claude Code writes itself while its login is
missing, and `/login` signs it in, recorded as Claude Code records a local command."""

from collections.abc import Callable, Iterable, Iterator
from pathlib import Path
from typing import Any
from uuid import uuid4

SIGNED_OUT = Path.home() / ".claude" / "fixture-signed-out"
ERROR = "Not logged in · Please run /login"


def refuse(stand_in: Any, text: str, show_prompt: Callable[..., None]) -> None:
    if text == "/login":
        SIGNED_OUT.unlink()
        stand_in.said("/login", "Login successful")
        return
    stand_in.hook("UserPromptSubmit", prompt=text)
    stand_in.entry("user", message={"role": "user", "content": text})
    words = [{"type": "text", "text": ERROR}]
    message = {"id": f"msg_{uuid4().hex}", "model": "<synthetic>", "role": "assistant"}
    stand_in.entry("assistant", message=message | {"content": words}, isApiErrorMessage=True)
    show_prompt(ERROR)
    stand_in.hook("Stop", last_assistant_message=ERROR, stop_hook_active=False)


def taken(
    stand_in: Any, messages: Iterable[str], show_prompt: Callable[..., None]
) -> Iterator[str]:
    """The messages the stand-in takes: while it is not signed in, all but `/exit` are refused."""
    for message in messages:
        if message != "/exit" and SIGNED_OUT.exists():
            refuse(stand_in, message, show_prompt)
        else:
            yield message
