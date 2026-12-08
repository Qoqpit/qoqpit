"""A stand-in for Claude Code in the claude-code plugin's tests on the local place.

It takes what the plugin gives Claude Code (`--session-id` or `--resume`, `--settings`),
runs the settings' hooks with the events Claude Code gives them, keeps its transcript
and its status where Claude Code keeps them, under `$HOME/.claude`, and answers each
message with `Echo: <message>`, ending on `/exit`; `/model` opens the picker of
`claude_stand_in_picker.py` and `work on it` works until Esc. In a folder `$HOME/.claude.json` does
not trust it shows the trust question and waits, as Claude Code does, before any hook: for a
folder inside a Git repository it asks about the repository and keeps the trust for its root, the
main repository's for a linked worktree, and for a folder with `.claude/settings.json` it says
that trusting loads them.
"""

import hashlib
import json
import os
import re
import runpy
import subprocess
import sys
import time
import tty
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

PASTE = ("\x1b[200~", "\x1b[201~")
CONFIGURATION = Path.home() / ".claude"
LOGIN_VARIABLE = "CLAUDE_CODE_OAUTH_TOKEN"
LOGIN_SIGNAL = "invented-claude-setup-login"
LOGIN_FILE = ".claude/.credentials.json"
SAVED_LOGIN = b'{"test":"remote-claude-login"}\n'
DRAFT_FIXTURE = ".fixture-claude-composer"
HOLD_FIRST_REDRAW = ".fixture-hold-first-redraw"
RULE = "─" * 24
COLLAPSE = 800
"""Claude Code shows a paste of more characters, or of more than three lines, as one row."""
PICKER = runpy.run_path(str(Path(__file__).with_name("claude_stand_in_picker.py")))


def login() -> str:
    if not (Path.home() / ".require-claude-login").exists():
        return "fixture"
    if os.environ.get(LOGIN_VARIABLE) == LOGIN_SIGNAL:
        return "carried"
    path = Path.home() / LOGIN_FILE
    return "saved" if path.is_file() and path.read_bytes() == SAVED_LOGIN else ""


def main() -> None:
    identity = login()
    if sys.argv[1:] == ["auth", "status"]:
        show(json.dumps({"loggedIn": bool(identity)}))
        sys.exit(0 if identity else 1)
    if not identity:
        sys.exit("Sign in to the Claude Code fixture.")
    if "-p" in sys.argv[1:] and option("--output-format") == "json":
        answer_once()
        return
    if "-p" in sys.argv[1:]:
        list_models()
        return
    if identity != "fixture":
        (Path.home() / ".claude-test-identity").write_text(identity)
    StandIn().run()


MODEL_ROWS: list[tuple[str, ...]] = [
    ("default", "Default (recommended)", "Use the default model (currently Opus 5.5)"),
    ("opus", "Opus 5.5", "Custom Opus model (claude-opus-5-5[1m])", "claude-opus-5-5"),
    ("sonnet", "Sonnet 5.5", "Custom Sonnet model (claude-sonnet-5-5[1m])", "claude-sonnet-5-5"),
    ("claude-opus-4-8[1m]", "Opus 4.8", "Newer version available", "claude-opus-4-8"),
]
FAMILY_ROWS: list[tuple[str, ...]] = [
    MODEL_ROWS[0],
    ("opus", "Opus", "Opus 5.5 · Best for everyday, complex tasks", "claude-opus-5-5"),
    ("haiku", "Haiku", "Haiku 5.5 · Fastest for quick answers", "claude-haiku-5-5"),
]


def model_rows(rows: list[tuple[str, ...]] = MODEL_ROWS) -> list[dict[str, str]]:
    keys = ("value", "displayName", "description", "resolvedModel")
    return [dict(zip(keys, row, strict=False)) for row in rows]


def list_models() -> None:
    """Answer an SDK `initialize` request with the picker's rows, as Claude Code's print mode
    does: named by family in a home without settings, as a fresh account's are, or else as
    `.fixture-models` gives them; with `.fixture-models-closed`, end without an answer."""
    (Path.home() / ".claude-models-asked").write_text(json.dumps(sys.argv[1:]))
    request = json.loads(sys.stdin.readline())
    if (Path.home() / ".fixture-models-closed").exists():
        sys.exit(1)
    show(json.dumps({"type": "system", "subtype": "status"}))
    response = {"subtype": "success", "request_id": request["request_id"]}
    response["response"] = {"models": listed_rows()}
    show(json.dumps({"type": "control_response", "response": response}))


def listed_rows() -> list[dict[str, Any]]:
    fixture = Path.home() / ".fixture-models"
    fresh = not (CONFIGURATION / "settings.json").exists()
    rows = model_rows(FAMILY_ROWS if fresh else MODEL_ROWS)
    return list(json.loads(fixture.read_text())) if fixture.exists() else list(rows)


NAME_ANSWER = "Login flow"


def answer_once() -> None:
    """Answer one question in print mode as Claude Code's JSON result does, with the words
    of `.fixture-answer` or else `NAME_ANSWER`, noting the arguments and the question in
    `.claude-question-asked`; with `.fixture-answer-fails`, end with an error instead."""
    question = sys.stdin.read()
    asked = {"arguments": sys.argv[1:], "question": question, "folder": str(Path.cwd())}
    (Path.home() / ".claude-question-asked").write_text(json.dumps(asked))
    if (Path.home() / ".fixture-answer-fails").exists():
        sys.exit("API Error: the stand-in refuses")
    fixture = Path.home() / ".fixture-answer"
    show(claude_result(fixture.read_text() if fixture.exists() else NAME_ANSWER))


def claude_result(text: str) -> str:
    """Claude Code's JSON result of a print-mode answer of `text`."""
    usage = {"input_tokens": 120, "cache_creation_input_tokens": 0, "output_tokens": 4}
    result = {
        "type": "result",
        "subtype": "success",
        "is_error": False,
        "result": text,
        "session_id": "stand-in-question",
        "total_cost_usd": 0.000137,
        "usage": usage | {"cache_read_input_tokens": 30},
        "modelUsage": {"claude-haiku-stand-in": {"inputTokens": 120, "outputTokens": 4}},
    }
    return json.dumps(result)


def show(*lines: str) -> None:
    sys.stdout.write("\n".join(lines) + "\n")
    sys.stdout.flush()


def option(name: str) -> str | None:
    arguments = sys.argv[1:]
    return arguments[arguments.index(name) + 1] if name in arguments else None


def wrapped(line: str, width: int) -> list[str]:
    """The rows Claude Code draws a line in: broken at a space, which it leaves out, and inside
    a word longer than the row."""
    rows, row = [], ""
    for word in re.findall(r" *[^ ]+", line) or [""]:
        if row and len(row) + len(word) > width:
            rows.append(row)
            row = ""
        row += word.lstrip(" ") if not row and rows else word
        while len(row) > width:
            rows.append(row[:width])
            row = row[width:]
    return [*rows, row]


def composer(draft: str) -> None:
    height, width = os.get_terminal_size(0).lines, os.get_terminal_size(0).columns
    lines = draft.split("\n")
    if len(lines) > 3 or len(draft) > COLLAPSE:
        lines = [f"[Pasted text #1 +{len(lines) - 1} lines]"]
    shown = [row for line in lines for row in wrapped(line, width - 4)]
    rows = [f"\u276f\xa0{shown[0]}", *(f"  {row}" for row in shown[1:])]
    rows = [row.rstrip(" ") for row in rows[:-1]] + rows[-1:]
    # A taller draft scrolls to its last rows and says how many are out of view above.
    hidden = max(0, len(rows) - max(3, (height - 10) // 2))
    rows = rows[hidden:]
    above = f"─── ↑ {hidden} more ".ljust(width, "─") if hidden else "─" * width
    top = height - len(rows) - 2
    contents = "\r\n".join([above, *rows, "─" * width, "  Fixture status"])
    caret = f"\x1b[{top + len(rows)};{len(rows[-1]) + 1}H"
    sys.stdout.write(f"\x1b[2J\x1b[{top};1H{contents}{caret}")
    sys.stdout.flush()


def show_prompt(*status: str) -> None:
    rows = (RULE, "\u276f", RULE, *status, ">")
    sys.stdout.write("".join(f"\r\n\x1b[2K{row}" for row in rows) + "\r\n\x1b[J")
    sys.stdout.flush()


def composer_messages() -> Iterator[str]:
    tty.setraw(0)
    dedicated = (Path.home() / DRAFT_FIXTURE).exists()
    if dedicated:
        composer("")
    paste, end = (mark.encode() for mark in PASTE)
    pending = b""
    while chunk := os.read(0, 4096):
        redraw = False
        for byte in chunk:
            if byte == 0x15:
                pending = b""
            elif byte == 0x0D:
                message, pending = pending, b""
                yield message.replace(paste, b"").replace(end, b"").decode()
                if dedicated:
                    composer("")
                redraw = False
                continue
            else:
                pending += bytes([byte])
            redraw = True
        paste_started = (pending and paste.startswith(pending)) or pending.count(
            paste
        ) > pending.count(end)
        if redraw and not paste_started:
            composer(pending.replace(paste, b"").replace(end, b"").decode(errors="replace"))


def main_root(path: Path) -> Path:
    """The repository's root for a folder holding `.git`, the main one's for a linked worktree,
    and the folder itself for another Git link, such as a submodule's."""
    git = path / ".git"
    if git.is_dir():
        return path
    gitdir = (path / git.read_text().removeprefix("gitdir: ").strip()).resolve()
    common = gitdir / "commondir"
    return (gitdir / common.read_text().strip()).resolve().parent if common.exists() else path


class StandIn:
    def __init__(self) -> None:
        self.folder = str(Path.cwd())
        self.conversation = option("--session-id") or option("--resume") or str(uuid4())
        project = re.sub(r"[^A-Za-z0-9]", "-", self.folder)
        self.transcript = CONFIGURATION / "projects" / project / f"{self.conversation}.jsonl"
        settings = option("--settings")
        self.hooks = json.loads(Path(settings).read_text())["hooks"] if settings else {}
        self.status = CONFIGURATION / "sessions" / f"{os.getpid()}.json"
        self.model, self.effort = option("--model") or "default", option("--effort") or "high"
        self.replies_as = "claude-stand-in"

    def trusted(self) -> bool:
        known = Path.home() / ".claude.json"
        projects = json.loads(known.read_text()).get("projects", {}) if known.exists() else {}
        folder = Path(self.folder)
        return any(
            projects.get(str(path), {}).get("hasTrustDialogAccepted")
            for path in (folder, *folder.parents, Path(self.repository()))
        )

    def repository(self) -> str:
        folder = Path(self.folder)
        found = next((path for path in (folder, *folder.parents) if (path / ".git").exists()), None)
        return self.folder if found is None else str(main_root(found))

    def ask_trust(self) -> bool:
        tty.setraw(0)
        override = Path.home() / ".fixture-workspace-screen"
        fixture = override.read_text() if override.exists() else ""
        shown = str(Path(self.folder).parent) if fixture == "parent" else self.folder
        prefix = (
            ("The following was copied from an earlier terminal.",) if fixture == "copy" else ()
        )
        root = self.repository()
        answer = "Yes, I trust this folder" + (" and its repository" if root != self.folder else "")
        loads = (Path(self.folder) / ".claude" / "settings.json").exists()
        yes = False
        while True:
            no_line = "   No, exit" if yes else " \u276f No, exit"
            yes_line = f" \u276f {answer}" if yes else f"   {answer}"
            rows = (
                *prefix,
                RULE,
                " Accessing workspace:",
                "",
                f" {shown}",
                "",
                " Quick safety check: Is this a project you created or one you trust?",
                " (Like your own code, a well-known open source project, or work from your team).",
                " If not, take a moment to review what's in this folder first.",
                " Claude Code'll be able to read, edit, and execute files here.",
                *((" Trusting this folder loads .claude/settings.json.",) if loads else ()),
                " Security guide",
                *(
                    (
                        " This folder is part of the repository at:",
                        f" {root}",
                        " Saying yes trusts that whole repository, including anything added there",
                        " later, and its settings can run commands.",
                    )
                    if root != self.folder
                    else ()
                ),
                "",
                no_line,
                yes_line,
                "",
                " Enter to confirm · Esc to cancel",
            )
            sys.stdout.write("\x1b[2J\x1b[H" + "\r\n".join(rows))
            sys.stdout.flush()
            keys = os.read(0, 32)
            if fixture and keys:
                (Path.home() / ".fixture-workspace-input").write_bytes(keys)
            if keys == b"\x1b[B":
                yes = True
            elif keys == b"\r" and yes:
                known = Path.home() / ".claude.json"
                config = json.loads(known.read_text()) if known.exists() else {}
                projects = config.setdefault("projects", {})
                projects.setdefault(root, {})["hasTrustDialogAccepted"] = True
                known.write_text(json.dumps(config))
                sys.stdout.write("\x1b[2J\x1b[H")
                return True
            elif keys in {b"", b"\r", b"\x1b"}:
                return False

    def hook(self, name: str, **fields: Any) -> None:
        event = {
            "session_id": self.conversation,
            "transcript_path": str(self.transcript),
            "cwd": self.folder,
            "hook_event_name": name,
            **fields,
        }
        for group in self.hooks.get(name, []):
            for hook in group["hooks"]:
                subprocess.run(  # noqa: S602 - a hook is a shell line, as Claude Code runs it
                    hook["command"], shell=True, input=json.dumps(event).encode(), check=False
                )

    def entry(self, kind: str, **fields: Any) -> None:
        self.transcript.parent.mkdir(parents=True, exist_ok=True)
        line = {"type": kind, "uuid": str(uuid4()), "timestamp": datetime.now(UTC).isoformat()}
        with self.transcript.open("a") as transcript:
            transcript.write(json.dumps(line | {"sessionId": self.conversation, **fields}) + "\n")

    def state(self, status: str) -> None:
        self.status.parent.mkdir(parents=True, exist_ok=True)
        self.status.write_text(
            json.dumps({"pid": os.getpid(), "sessionId": self.conversation, "status": status})
        )

    def answer(self, text: str, number: int, *, show_reply: bool = False) -> None:
        self.hook("UserPromptSubmit", prompt=text)
        self.state("busy")
        self.entry("user", message={"role": "user", "content": text})
        usage = {
            "input_tokens": 10,
            "cache_creation_input_tokens": 20,
            "cache_read_input_tokens": 30,
            "output_tokens": 5,
        }
        helper = os.environ.get("QOQPIT_NATIVE_FIXTURE")
        remembered = runpy.run_path(helper)["answer"](self.transcript, text) if helper else None
        words = remembered or f"Echo: {text}"
        content = [{"type": "text", "text": words}]
        message = {
            "id": uuid4().hex if remembered else f"msg_{number}",
            "model": self.replies_as,
            "role": "assistant",
        }
        self.entry(
            "assistant", message=message | {"content": content, "usage": usage}, effort=self.effort
        )
        hold = Path.home() / HOLD_FIRST_REDRAW
        delayed = show_reply and number == 0 and hold.exists()
        if show_reply and not delayed:
            show_prompt(words)
        self.hook("Stop", last_assistant_message=words, stop_hook_active=False)
        self.state("idle")
        if delayed:
            while hold.exists():
                time.sleep(0.01)
            show_prompt(words)

    def native_queue(self) -> None:
        queued: list[str] = []
        for number, message in enumerate(composer_messages()):
            if message == "/exit":
                return
            if message == "Hold the fixture turn":
                self.hook("UserPromptSubmit", prompt=message)
                self.state("busy")
                self.entry("user", message={"role": "user", "content": message})
            elif message == "Release the fixture queue":
                for index, text in enumerate(reversed(queued)):
                    self.entry("queue-operation", operation="dequeue")
                    self.answer(text, number + index)
                queued.clear()
            else:
                queued.append(message)
                self.entry("queue-operation", operation="enqueue", content=message)
            if not (Path.home() / DRAFT_FIXTURE).exists():
                show_prompt()

    def run(self) -> None:
        if not self.trusted() and not self.ask_trust():
            return
        if key := os.environ.get("QOQPIT_TEST_KEY"):
            marker = "resumed" if option("--resume") else "started"
            (Path.home() / f"model-key-{marker}").write_text(
                hashlib.sha256(key.encode()).hexdigest()
            )
        self.hook("SessionStart", source="resume" if option("--resume") else "startup")
        self.state("idle")
        if (Path.home() / ".fixture-permission-mode").exists():
            tty.setraw(0)
            rows = (
                RULE,
                "Make auto mode your default permission mode?",
                "\u276f Yes, set auto mode as my default permission mode",
                "  No, keep manual mode",
            )
            sys.stdout.write("\x1b[2J\x1b[H" + "\r\n".join(rows))
            sys.stdout.flush()
            (Path.home() / ".fixture-permission-input").write_bytes(os.read(0, 32))
            return
        if not (Path.home() / DRAFT_FIXTURE).exists():
            show_prompt()
        if (Path.home() / ".fixture-native-queue").exists():
            self.native_queue()
        else:
            self.echo()
        self.hook("SessionEnd", reason="prompt_input_exit")
        self.status.unlink(missing_ok=True)

    def reject(self, text: str) -> None:
        hold = Path.home() / ".fixture-hold-rejection"
        if hold.exists():
            while hold.exists():
                time.sleep(0.01)
            return
        command, _, args = text.partition(" ")
        warning = {
            "subtype": "informational",
            "level": "warning",
            "isMeta": False,
            "isSidechain": False,
        }
        id = str(uuid4())
        self.entry("system", uuid=id, content=f"Unknown command: {command}", **warning)
        if args:
            self.entry(
                "system", parentUuid=id, content=f"Args from unknown skill: {args}", **warning
            )

    def help(self) -> None:
        show("\x1b[2J\x1b[HClaude Code help", "←/→ to switch · Esc to close")
        while os.read(0, 1) != b"\x1b":
            pass
        show_prompt()

    def echo(self) -> None:
        show_reply = not (Path.home() / DRAFT_FIXTURE).exists()
        for number, message in enumerate(composer_messages()):
            if message == "/exit":
                break
            if message.partition(" ")[0] == "/fixture-unsupported":
                self.reject(message)
                show_prompt()
            elif message == "/help":
                self.help()
            elif message == "/model":
                self.choose_model()
            elif message.startswith("/autocompact "):
                PICKER["keep_window"](CONFIGURATION / "settings.json", self.model, message[13:])
                name = next((r[1] for r in MODEL_ROWS[1:] if f"({self.model})" in r[2]), self.model)
                self.said(message, f"Auto-compact window for {name} set to {message[13:]} tokens")
            elif message == "work on it":
                self.work(message)
            else:
                self.answer(message, number, show_reply=show_reply)

    def choose_model(self) -> None:
        rows = listed_rows()
        picker = PICKER["Picker"](rows, self.model, self.effort)
        screen, choice = picker.open(), None
        while screen is not None:
            sys.stdout.write("\r\n".join(screen))
            sys.stdout.flush()
            for key in PICKER["keys"](os.read(0, 64)):
                screen, choice = picker.press(key)
                if screen is None:
                    break
        sys.stdout.write("\x1b[2J\x1b[H")
        if choice is None:
            show_prompt()
            return
        model, effort, session = choice
        if not session:
            PICKER["save_default"](CONFIGURATION / "settings.json", model, effort)
        self.said("/model", picker.said(model, effort, session=session))
        row = next(row for row in rows if PICKER["row_id"](row) == model)
        self.replies_as = row.get("resolvedModel") or model
        self.model, self.effort = model, effort

    def said(self, command: str, words: str) -> None:
        name, _, args = command.partition(" ")
        given = f"<command-name>{name}</command-name>\n<command-args>{args}</command-args>"
        self.entry("user", message={"role": "user", "content": given})
        said = f"<local-command-stdout>{words}</local-command-stdout>"
        self.entry("user", message={"role": "user", "content": said})
        show_prompt(words)

    def work(self, text: str) -> None:
        self.hook("UserPromptSubmit", prompt=text)
        self.state("busy")
        self.entry("user", message={"role": "user", "content": text})
        while os.read(0, 1) != b"\x1b":
            pass
        stopped = [{"type": "text", "text": "[Request interrupted by user]"}]
        self.entry("user", message={"role": "user", "content": stopped})
        self.state("idle")
        show_prompt()


if __name__ == "__main__":
    main()
