"""The stand-in's skills, run as commands such as `/fixture-skill short`, written as Claude
Code 2.1.339 writes them: the command's message, name and arguments in tags, then the skill's
words as a meta entry, then its answer."""

from typing import Any
from uuid import uuid4

NAME = "/fixture-skill"
DONE = "Skill done."


def run(stand_in: Any, text: str) -> str | None:
    """Run `text` as the stand-in's skill and give the answer, or None for other text."""
    name, _, args = text.partition(" ")
    if name != NAME:
        return None
    stand_in.hook("UserPromptSubmit", prompt=text)
    stand_in.state("busy")
    given = f"<command-message>{name[1:]}</command-message>\n<command-name>{name}</command-name>"
    if args:
        given += f"\n<command-args>{args}</command-args>"
    stand_in.entry("user", message={"role": "user", "content": given})
    words = [{"type": "text", "text": "Base directory for this skill: /skills/fixture"}]
    stand_in.entry("user", isMeta=True, message={"role": "user", "content": words})
    message = {"id": uuid4().hex, "model": stand_in.replies_as, "role": "assistant"}
    content = [{"type": "text", "text": DONE}]
    stand_in.entry("assistant", message=message | {"content": content})
    stand_in.hook("Stop", last_assistant_message=DONE, stop_hook_active=False)
    stand_in.state("idle")
    return DONE
