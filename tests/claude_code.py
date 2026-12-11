"""The claude-code plugin's module and hook, loaded from its folder, and a driver that plays
Claude Code in a fake place as Claude Code 2.1.337 writes its hooks' events and its
transcript."""

import base64
import importlib.util
import json
import re
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from types import ModuleType
from typing import Any
from uuid import uuid4

import anyio

from qoqpit.kernel.event_images import EventImage
from qoqpit.kernel.harnesses import Harness, Running, Usage
from qoqpit.kernel.plugins import BUILT_IN
from qoqpit.plugin_api import asks
from qoqpit.testing.fake_harness import (
    Asks,
    AsksPermission,
    Calls,
    Ends,
    Finishes,
    Interrupted,
    Returns,
    Says,
    Step,
    Takes,
)
from qoqpit.testing.places import FakePlace
from qoqpit.testing.side_work_steps import (
    BeginsCompacting,
    Compacts,
    EndsInBackground,
    StartsInBackground,
)

FOLDER = BUILT_IN / "claude-code"
CONFIGURATION = "/fake/home/.claude"
"""Claude Code's configuration folder in the fake place."""
PASTE = (b"\x1b[200~", b"\x1b[201~")
FAST = {"check": 0.05, "quiet": 0.3, "start": 2, "settle": 0.05, "paste": 0.01, "end": 2}
RULE = "─" * 24
BACKGROUND = {"command": ("Bash", "command"), "subagent": ("Agent", "description")}


def load(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(f"claude_code_{name}", FOLDER / f"{name}.py")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


PLUGIN = load("plugin")
HOOK = load("hook")


def claude_code(**timing: float) -> Harness:
    harness: Harness = PLUGIN.ClaudeCode(PLUGIN.Timing(**(FAST | timing)))
    return harness


def transcript_of(folder: str, conversation: str) -> str:
    """Where Claude Code keeps a conversation's transcript."""
    project = re.sub(r"[^A-Za-z0-9]", "-", folder)
    return f"{CONFIGURATION}/projects/{project}/{conversation}.jsonl"


def state_file(running: Running) -> str:
    command = list(running.launch.command)
    return f"{PurePosixPath(command[command.index('--settings') + 1]).parent}/state.jsonl"


def usage_of(usage: Usage) -> dict[str, int]:
    return {
        "input_tokens": usage.fresh_input,
        "cache_creation_input_tokens": usage.cache_write,
        "cache_read_input_tokens": usage.cache_read,
        "output_tokens": usage.output,
    }


def claude_screen(keys: bytes) -> bytes:
    if b"to confirm" in keys.lower():
        return keys
    history, newline, draft = keys.rpartition(b"\r\n")
    text = draft.replace(PASTE[0], b"").replace(PASTE[1], b"").replace(b"\x1b", b"").decode()
    shown = text.replace("\n", "\r\n  ")
    return history + newline + f"{RULE}\r\n\u276f {shown}\r\n{RULE}\r\n".encode()


class ClaudeDriver:
    """Plays Claude Code: runs its events through the plugin's hook into the launch's
    state file, writes its transcript, and reads what was typed into its terminal. A
    message typed while it works is noted as queued, and taken without a hook."""

    def __init__(self, place: FakePlace, running: Running, *, start: bool = True) -> None:
        assert running.launch.conversation is not None
        assert running.terminal is not None
        self.place, self.running = place, running
        place.terminals_by_name[running.terminal].capture = claude_screen
        self.conversation = running.launch.conversation
        self.transcript = transcript_of(running.launch.folder, self.conversation)
        self.working, self.seen, self.last = False, 0, ""
        self.queued: list[str] = []
        self.trigger = "auto"
        if start:
            resumed = "--resume" in running.launch.command
            self.hook("SessionStart", source="resume" if resumed else "startup")

    def hook(self, name: str, **fields: Any) -> None:
        event = {
            "session_id": self.conversation,
            "transcript_path": self.transcript,
            "cwd": self.running.launch.folder,
            "hook_event_name": name,
            **fields,
        }
        line = json.dumps(HOOK.line(event, asks)).encode() + b"\n"
        self.place.append_file(state_file(self.running), line)

    def entry(self, kind: str, **fields: Any) -> None:
        line = {
            "type": kind,
            "uuid": str(uuid4()),
            "isSidechain": False,
            "timestamp": datetime.now(UTC).isoformat(),
            "sessionId": self.conversation,
            **fields,
        }
        self.place.append_file(self.transcript, json.dumps(line).encode() + b"\n")

    def reply(self, usage: Usage, block: dict[str, Any]) -> None:
        message = {"id": usage.reply, "model": usage.model, "role": "assistant"}
        effort = {"effort": usage.effort} if usage.effort is not None else {}
        self.entry(
            "assistant", message=message | {"content": [block], "usage": usage_of(usage)}, **effort
        )

    async def play(self, *steps: Step) -> None:
        received = await self.received()
        for text in received[self.seen :] if self.working else []:
            self.queued.append(text)
            self.entry("queue-operation", operation="enqueue", content=text)
            self.hook("UserPromptSubmit", prompt=text)
        self.seen = len(received)
        for step in steps:
            self.step(step)
            self.working = isinstance(step, Takes | Says | Asks | Calls | Returns)
            self.working |= isinstance(step, StartsInBackground)

    def step(self, step: Step) -> None:
        match step:
            case Takes(text, _, images):
                if text in self.queued:
                    self.queued.remove(text)
                    self.entry("queue-operation", operation="dequeue")
                else:
                    self.hook("UserPromptSubmit", prompt=text)
                content = [*image_blocks(images), {"type": "text", "text": text}]
                self.entry("user", message={"role": "user", "content": content if images else text})
            case Says(text, usage) | Asks(text, usage):
                self.reply(usage, {"type": "text", "text": text})
                self.last = text
            case Calls(tool, text, call, usage) | AsksPermission(tool, text, call, usage):
                use = {"type": "tool_use", "id": call, "name": tool, "input": json.loads(text)}
                self.reply(usage, use)
                self.hook("PreToolUse", tool_name=tool, tool_input=use["input"])
                if isinstance(step, AsksPermission):
                    self.hook("PermissionRequest", tool_name=tool)
            case Returns(call, output, error, images):
                given = [{"type": "text", "text": output}, *image_blocks(images)]
                result: dict[str, Any] = {"type": "tool_result", "tool_use_id": call}
                result["content"] = given if images else output
                content = [result | {"is_error": error}]
                self.entry("user", message={"role": "user", "content": content})
            case Finishes():
                self.hook("Stop", last_assistant_message=self.last, stop_hook_active=False)
            case Interrupted():
                stopped = [{"type": "text", "text": "[Request interrupted by user]"}]
                self.entry("user", message={"role": "user", "content": stopped})
            case Ends():
                self.hook("SessionEnd", reason="prompt_input_exit")
            case _:
                self.side(step)

    def side(self, step: Step) -> None:
        """What Claude Code 2.1.337 writes of a compaction and of work in the background."""
        match step:
            case BeginsCompacting(trigger):
                self.trigger = trigger
                self.hook("PreCompact", trigger=trigger, custom_instructions="")
            case Compacts(before, after):
                told = {"trigger": self.trigger, "preTokens": before, "postTokens": after}
                self.entry(
                    "system",
                    subtype="compact_boundary",
                    content="Conversation compacted",
                    compactMetadata=told | {"durationMs": 14_000},
                    level="info",
                )
                summary = {"role": "user", "content": "This session is being continued."}
                self.entry("user", message=summary, isCompactSummary=True)
                self.hook("SessionStart", source="compact")
            case StartsInBackground(kind, label, call, usage):
                tool, key = BACKGROUND[kind]
                given = {key: label, "description": label, "run_in_background": True}
                self.reply(usage, {"type": "tool_use", "id": call, "name": tool, "input": given})
                self.hook("PreToolUse", tool_name=tool, tool_input=given)
                task, said = f"task-{call}", "Command running in background with ID: "
                facts: dict[str, Any] = {"stdout": "", "stderr": "", "backgroundTaskId": task}
                if kind == "subagent":
                    said = "Async agent launched successfully.\nagentId: "
                    facts = {"isAsync": True, "status": "async_launched", "agentId": task}
                result = {"type": "tool_result", "tool_use_id": call, "content": said + task}
                message = {"role": "user", "content": [result]}
                self.entry("user", message=message, toolUseResult=facts)
            case EndsInBackground(call):
                notice = (
                    f"<task-notification>\n<task-id>task-{call}</task-id>\n"
                    "<status>completed</status>\n<summary>Completed</summary>\n"
                    "</task-notification>"
                )
                message = {"role": "user", "content": notice}
                self.entry("user", message=message, turnOrigin="task_notification")

    def typed(self) -> bytes:
        assert self.running.terminal is not None
        return bytes(self.place.terminals_by_name[self.running.terminal].screen)

    async def received(self) -> list[str]:
        typed = self.typed().replace(PASTE[0], b"").replace(PASTE[1], b"")
        return [line for line in typed.replace(b"\x1b", b"").decode().split("\r\n") if line]

    async def instructions(self) -> str:
        command = list(self.running.launch.command)
        return command[command.index("--append-system-prompt") + 1]

    async def stops(self) -> int:
        return self.typed().replace(PASTE[0], b"").replace(PASTE[1], b"").count(b"\x1b")


def image_blocks(images: Sequence[EventImage]) -> list[dict[str, Any]]:
    """Pictures as Claude Code writes them in its transcript."""
    return [
        {
            "type": "image",
            "source": {
                "type": "base64",
                "media_type": image.mime,
                "data": base64.b64encode(image.data).decode(),
            },
        }
        for image in images
    ]


async def typed(place: FakePlace, terminal: str, text: str) -> None:
    """Wait until `text` was typed into the terminal."""
    async with place.attach(terminal) as attachment:
        seen = b""
        with anyio.fail_after(2):
            while text.encode() not in seen:
                seen += await attachment.read()


def recorded(name: str) -> bytes:
    return (Path(__file__).parent / "fixtures" / "claude-code" / name).read_bytes()
