"""The codex plugin's modules, loaded from its folder, and a driver that plays Codex in a fake
place as Codex 0.174.0 writes its session file and draws its screen."""

import base64
import importlib.util
import json
import re
import sys
import tomllib
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from types import ModuleType
from typing import Any
from uuid import uuid4

from qoqpit.kernel.event_images import EventImage
from qoqpit.kernel.harnesses import Harness, Model, Running, Usage
from qoqpit.kernel.places import CommandResult
from qoqpit.kernel.plugins import BUILT_IN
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
from qoqpit.testing.side_work_steps import BeginsCompacting, Compacts

FOLDER = BUILT_IN / "codex"
STAND_IN = Path(__file__).parent / "codex_stand_in.py"
STAND_IN_EXEC = Path(__file__).parent / "codex_stand_in_exec.py"
FIXTURES = Path(__file__).parent / "fixtures" / "codex"
SESSIONS = "/fake/home/.codex/sessions/2026/12/04"
"""Where Codex keeps the session files of the day in the fake place."""
FAST = {"check": 0.05, "quiet": 0.2, "find": 0.2, "start": 2, "paste": 0.01, "end": 2}
CATALOG = (Model("model-sol", "Model Sol"), Model("model-luna", "Model Luna"))
RULE = "\u2500" * 50 + "\r\n"
BOX = (
    RULE
    + "\x1b[1m\u203a\x1b[0m \x1b[2mAsk Codex to do anything\x1b[0m\r\n"
    + RULE
    + "  ? for shortcuts\r\n"
)
APPROVAL = (
    "  Would you like to run the following command?\r\n  $ make\r\n"
    "\u203a 1. Yes, proceed (y)\r\n  2. No, and tell Codex what to do differently (esc)\r\n"
    "  Press enter to confirm or esc to cancel\r\n"
)
PASTED = re.compile(rb"\x1b\[200~(.*?)\x1b\[201~", re.DOTALL)
COMPACTING = "\u2022 Compacting context (3s \u2022 esc to interrupt)\r\n"
EXEC_RUN = (
    'const r=await tools.exec_command({cmd:"git status --short",max_output_tokens:2000});text(r);'
)
EXEC_SEARCH = (
    'const r=await tools.web__run({search_query:[{q:"codex code mode exec"}],'
    'response_length:"short"});text(r);'
)
EXEC_MANY = (
    "const cmds=[\n`sed -n '1,40p' src/app.py`,\n\"rg -n 'login' src\"\n];\n"
    "const r=await Promise.allSettled(cmds.map((cmd)=>tools.exec_command({cmd})));\n"
    "r.forEach((v)=>text(v));"
)
EXEC_PATCH = (
    "text(await tools.apply_patch(`*** Begin Patch\n*** Update File: src/app.py\n@@\n-old\n"
    "+new\n*** End Patch`));"
)
EXEC_OPEN = (
    'text(await tools.web__run({open:[{ref_id:"https://example.com/docs"}],'
    'response_length:"short"}));'
)
"""Code Codex 0.175 runs through `exec`, its code mode's one tool, as its session files hold
it: a command, a web search, several commands at once, a patch, a page opened."""


def draft_screen(text: str) -> str:
    rows = text.replace("\n", "\r\n  ")
    return BOX.replace("\x1b[2mAsk Codex to do anything\x1b[0m", rows)


def capture_codex(keys: bytes) -> bytes:
    previous, box, tail = keys.rpartition(BOX.encode())
    _, _, draft = tail.rpartition(b"\r\n")
    if box and (match := PASTED.fullmatch(draft)):
        return draft_screen(match[1].decode()).encode()
    if box and not draft and PASTED.match(tail):
        return previous + box
    return keys


def load(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(f"codex_{name}", FOLDER / f"{name}.py")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


PLUGIN = load("plugin")
FIND = load("find")


def codex(catalog: Sequence[Model] = CATALOG, **timing: float) -> Harness:
    harness: Harness = PLUGIN.Codex(PLUGIN.Timing(**(FAST | timing)), catalog)
    return harness


def stand_in(folder: Path) -> Path:
    """A `codex` in `folder` that runs the stand-in for Codex, `codex_stand_in_exec.py` for
    `codex exec`."""
    program = folder / "codex"
    asked = f'[ "$1" = exec ] && exec "{sys.executable}" -I "{STAND_IN_EXEC}" "$@"\n'
    program.write_text(f'#!/bin/sh\n{asked}exec "{sys.executable}" -I "{STAND_IN}" "$@"\n')
    program.chmod(0o755)
    return program


def recorded(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


class CodexPlace(FakePlace):
    """A fake place in which `find.py` finds the session file each terminal's Codex holds
    open, as the driver says (`rollouts`, by process id)."""

    def __init__(self) -> None:
        super().__init__()
        self.rollouts: dict[int, list[str]] = {}

    async def run(
        self, command: Sequence[str], time_limit: float, folder: str | None = None
    ) -> CommandResult:
        if list(command[:3]) == ["python3", "-I", "-c"] and command[3] == PLUGIN.FIND:
            paths = self.rollouts.get(int(command[4]), []) if len(command) > 4 else []
            source = None
            if len(paths) > 1:
                return CommandResult(1, b"", b"several paths", timed_out=False)
            if paths:
                path = paths[0]
                file = self.files[path]
                source = (
                    [path, 0, id(file), len(file.data), True, 0]
                    if list(command[5:6]) == ["--input-source"]
                    else [path, 0]
                )
            return CommandResult(0, json.dumps(source).encode(), b"", timed_out=False)
        return await super().run(command, time_limit, folder)


def counts(usage: Usage) -> dict[str, int]:
    given = usage.fresh_input + usage.cache_write + usage.cache_read
    return {
        "input_tokens": given,
        "cached_input_tokens": usage.cache_read,
        "cache_write_input_tokens": usage.cache_write,
        "output_tokens": usage.output,
        "reasoning_output_tokens": 0,
        "total_tokens": given + usage.output,
    }


def addresses(images: Sequence[EventImage], kind: str) -> list[dict[str, Any]]:
    """Pictures as Codex writes them for the model: each a `data:` address."""
    return [
        {
            "type": kind,
            "image_url": f"data:{image.mime};base64,{base64.b64encode(image.data).decode()}",
            "detail": "original",
        }
        for image in images
    ]


class CodexDriver:
    """Plays Codex: draws its message box, writes its session file once it takes a first
    message, which its process then holds open, and reads what was typed into its terminal.
    An approval it asks for is drawn on the screen and in no file, and so is a compaction
    under way, which the file records once it ended. Work in the background it does not
    play: where Codex records its end is not established."""

    def __init__(self, place: CodexPlace, running: Running) -> None:
        assert running.terminal is not None
        self.place, self.running = place, running
        self.terminal = place.terminals_by_name[running.terminal]
        self.terminal.capture = capture_codex
        resumed = running.launch.conversation
        self.thread = resumed or str(uuid4())
        earlier = [path for path in place.files if resumed and path.endswith(f"-{resumed}.jsonl")]
        self.path = (
            earlier[0] if earlier else f"{SESSIONS}/rollout-2026-12-04T10-00-00-{self.thread}.jsonl"
        )
        self.working, self.last, self.total = False, "", 0
        self.turn: tuple[str, str | None] = ("", None)
        self.terminal.output(BOX.encode())

    def line(self, kind: str, payload: dict[str, Any]) -> None:
        if self.path not in self.place.files:
            meta = {"id": self.thread, "cwd": self.running.launch.folder, "source": "cli"}
            self.write("session_meta", meta | {"originator": "codex-tui", "cli_version": "0.174.0"})
        self.place.rollouts[self.terminal.info.pid or 0] = [self.path]
        self.write(kind, payload)

    def write(self, kind: str, payload: dict[str, Any]) -> None:
        line = {"timestamp": datetime.now(UTC).isoformat(), "type": kind, "payload": payload}
        self.place.append_file(self.path, json.dumps(line).encode() + b"\n")

    def event(self, kind: str, **fields: Any) -> None:
        self.line("event_msg", {"type": kind, **fields})

    def item(self, kind: str, **fields: Any) -> None:
        self.event("item_completed", thread_id=self.thread, item={"type": kind, **fields})

    def usage(self, usage: Usage) -> None:
        if not self.turn[0] or self.turn[1] != usage.effort:
            self.turn = (str(uuid4()), usage.effort)
            context = {"turn_id": self.turn[0], "model": usage.model, "effort": usage.effort}
            self.line("turn_context", context)
        record = {"response_id": usage.reply, "model": usage.model, "usage": counts(usage)}
        self.line("token_usage_record", record | {"turn_id": self.turn[0]})
        self.total += counts(usage)["total_tokens"]
        self.event(
            "token_count", info={"last_token_usage": counts(usage), "total_tokens": self.total}
        )

    def call(self, tool: str, text: str, call: str, usage: Usage) -> None:
        """A call as Codex writes it: `exec`, its code mode's tool, with the code it runs as its
        input, any other tool with its arguments."""
        given = {"input": text} if tool == "exec" else {"arguments": text}
        kind = "custom_tool_call" if tool == "exec" else "function_call"
        self.line("response_item", {"type": kind, "name": tool, "call_id": call} | given)
        self.usage(usage)

    async def play(self, *steps: Step) -> None:
        for step in steps:
            self.step(step)
            self.working = isinstance(step, Takes | Says | Asks | Calls | AsksPermission | Returns)

    def step(self, step: Step) -> None:
        match step:
            case Takes(text, _, images):
                if not self.working:
                    self.turn = ("", None)
                    self.event("task_started", turn_id=str(uuid4()))
                given = [*addresses(images, "input_image"), {"type": "input_text", "text": text}]
                self.line("response_item", {"type": "message", "role": "user", "content": given})
                named = [
                    {"type": "local_image", "path": f"/work/clipboard-{n}.png"}
                    for n, _ in enumerate(images)
                ]
                content = [*named, {"type": "text", "text": text}]
                self.item("UserMessage", id=str(uuid4()), content=content)
            case Says(text, usage) | Asks(text, usage):
                self.item(
                    "AgentMessage",
                    id=f"msg_{uuid4().hex}",
                    content=[{"type": "Text", "text": text}],
                )
                self.usage(usage)
                self.last = text
            case Calls(tool, text, call, usage):
                self.call(tool, text, call, usage)
            case AsksPermission(tool, text, call, usage):
                self.call(tool, text, call, usage)
                self.terminal.output(APPROVAL.encode())
            case Returns(call, output, error, images):
                self.terminal.output(BOX.encode())
                self.item("CommandExecution", id=call, status="failed" if error else "completed")
                given = [{"type": "input_text", "text": output}, *addresses(images, "input_image")]
                self.line(
                    "response_item",
                    {
                        "type": "custom_tool_call_output" if images else "function_call_output",
                        "call_id": call,
                        "output": given if images else output,
                    },
                )
            case Finishes():
                self.event("task_complete", last_agent_message=self.last or None)
                self.terminal.output(BOX.encode())
            case Interrupted():
                self.event("turn_aborted", reason="interrupted")
            case Ends():
                self.terminal.info = type(self.terminal.info)(
                    **{**vars(self.terminal.info), "alive": False}
                )
            case _:
                self.side(step)

    def side(self, step: Step) -> None:
        """What Codex writes of a compaction: its status above the message box while it
        runs, its record once it ended, between the counts before and after it."""
        match step:
            case BeginsCompacting():
                self.terminal.screen[:] = (COMPACTING + BOX).encode()
            case Compacts(before, after):
                self.event("token_count", info={"last_token_usage": {"input_tokens": before}})
                self.write("compacted", {"message": "Summary of the conversation so far."})
                left = {"input_tokens": 0, "output_tokens": 0, "total_tokens": after}
                self.event("token_count", info={"last_token_usage": left})
                self.terminal.screen[:] = BOX.encode()

    async def received(self) -> list[str]:
        return [text.decode() for text in PASTED.findall(bytes(self.terminal.screen))]

    async def instructions(self) -> str:
        for value in self.running.launch.command:
            if value.startswith("developer_instructions="):
                return str(tomllib.loads(value)["developer_instructions"])
        return ""

    async def stops(self) -> int:
        return len(re.findall(rb"\x1b(?!\[)", bytes(self.terminal.screen)))
