"""A stand-in for Codex in the codex plugin's tests.

`codex debug models` prints `fixtures/codex/models.json`. Otherwise it takes what the plugin
gives Codex (`resume <id>`, `--model`, `-c developer_instructions=...`) and draws its message
box. It first draws the empty box Codex shows while it loads. Without `$CODEX_HOME/auth.json`
it asks the person to sign in, and it then waits. In a Git folder its `config.toml` does not
trust it asks whether to trust the repository's root, in Codex's words, and keeps the answer
there; a folder outside any Git repository is not asked about. With
`QOQPIT_FIXTURE_HOOKS_REVIEW` it then asks to review hooks and waits until `3` continues without
trusting them. Keys typed into either question are kept in `$CODEX_HOME/fixture-keys`. It keeps
its session file where Codex keeps it, opened at the first message and held open, in the shapes
Codex 0.174.0 writes.
It answers each message with `Echo: <message>`, works on a message that begins with `work on`
until Esc, refuses every message for the model `model-luna`, which the account does not offer,
and ends on `/exit`.
"""

import ctypes
import json
import os
import runpy
import sys
import termios
import time
import tomllib
import tty
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import IO, Any
from uuid import uuid4

PASTE = (b"\x1b[200~", b"\x1b[201~")
RULE = "\u2500" * 50
MODELS = Path(__file__).parent / "fixtures" / "codex" / "models.json"
UNAVAILABLE = "model-luna"
HOME = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")


def show(*lines: str) -> None:
    sys.stdout.write("\r\n".join(lines) + "\r\n")
    sys.stdout.flush()


def option(name: str) -> str | None:
    arguments = sys.argv[1:]
    return arguments[arguments.index(name) + 1] if name in arguments else None


def settings() -> dict[str, Any]:
    config = HOME / "config.toml"
    return tomllib.loads(config.read_text()) if config.exists() else {}


def instructions() -> str | None:
    given = [value for value in sys.argv[1:] if value.startswith("developer_instructions=")]
    return tomllib.loads(given[0])["developer_instructions"] if given else None


TRUST_QUESTION = (
    "  Trust this folder? Codex can read, edit, and run files here, subject to your",
    "  permission settings. Folder settings can run code automatically, even",
    "  without a model request. Continue only if you trust these files. Your trust",
    "  decision will be saved.",
)
TRUST_CHOICES = ("1. Trust and continue", "2. Back to Agent Command Center")
HOOKS_REVIEW = (
    "  Hooks need review",
    "  2 hooks are new or changed.",
    "  Hooks can run outside the sandbox after you trust them.",
    "\x1b[1;7m\u203a 1. Review hooks",
    "\x1b[0m  2. Trust all and continue",
    "  3. Continue without trusting (hooks won't run)",
    "  enter confirm · esc skip",
)


def repository(folder: Path) -> Path | None:
    return next((path for path in (folder, *folder.parents) if (path / ".git").exists()), None)


def trusted(root: Path) -> bool:
    level: object = settings().get("projects", {}).get(str(root), {}).get("trust_level")
    return level == "trusted"


def kept_keys() -> Iterator[bytes]:
    while keys := os.read(0, 32):
        with (HOME / "fixture-keys").open("ab") as file:
            file.write(keys)
        yield keys


def login_status() -> None:
    if os.environ.get("CODEX_HOME") and not HOME.is_dir():
        sys.stderr.write("Error loading configuration: CODEX_HOME does not exist\n")
        sys.exit(1)
    if os.environ.get("QOQPIT_FIXTURE_LOGIN_WARNING"):
        sys.stderr.write("Warning: could not add CLI aliases to PATH\n")
    try:
        if (HOME / "keyring.fixture").exists() or isinstance(
            json.loads((HOME / "auth.json").read_bytes()), dict
        ):
            sys.stderr.write("Logged in using ChatGPT\n")
            return
    except FileNotFoundError:
        sys.stderr.write("Not logged in\n")
        sys.exit(1)
    except ValueError:
        sys.stderr.write("Could not read the native login\n")
        sys.exit(1)
    sys.exit(1)


def custom_provider() -> bool:
    saved = settings()
    provider = saved.get("model_providers", {}).get(saved.get("model_provider"), {})
    return bool(os.environ.get(provider.get("env_key", "")))


class StandIn:
    def __init__(self) -> None:
        self.folder = Path.cwd()
        self.resumed = sys.argv[-1] if "resume" in sys.argv[1:2] else None
        self.thread = self.resumed or str(uuid4())
        self.model = option("--model") or "model-sol"
        self.effort = str(settings().get("model_reasoning_effort", "medium"))
        self.turn = ""
        self.file: IO[str] | None = None
        self.working = False
        self.replies = 0

    def composer(self, *above: str, draft: str | None = None) -> None:
        if draft is not None and len(draft) > 1000:
            draft = f"[Pasted Content {len(draft)} chars]"
        rows = ["\x1b[2mAsk Codex to do anything\x1b[0m"] if draft is None else draft.split("\n")
        first, *continued = rows
        show(
            *above,
            RULE,
            f"\u203a {first}",
            *(f"  {row}" for row in continued),
            RULE,
            "  ? for shortcuts",
        )

    def write(self, kind: str, payload: dict[str, Any]) -> None:
        if self.file is None:
            self.file = self.open()
        line = {"timestamp": datetime.now(UTC).isoformat(), "type": kind, "payload": payload}
        self.file.write(json.dumps(line) + "\n")
        self.file.flush()

    def open(self) -> IO[str]:
        earlier = list((HOME / "sessions").glob(f"*/*/*/rollout-*-{self.thread}.jsonl"))
        now = datetime.now(UTC)
        path = (
            earlier[0]
            if earlier
            else HOME
            / "sessions"
            / now.strftime("%Y/%m/%d")
            / (f"rollout-{now.strftime('%Y-%m-%dT%H-%M-%S')}-{self.thread}.jsonl")
        )
        path.parent.mkdir(parents=True, exist_ok=True)
        file = path.open("a", encoding="utf-8")
        if not earlier:
            meta = {
                "id": self.thread,
                "cwd": str(self.folder),
                "source": "cli",
                "originator": "codex-tui",
                "timestamp": now.isoformat(),
            }
            line = {"timestamp": now.isoformat(), "type": "session_meta", "payload": meta}
            file.write(json.dumps(line) + "\n")
            told = instructions()
            if told is not None:
                content = [{"type": "input_text", "text": told}]
                item = {"type": "message", "role": "developer", "content": content}
                file.write(json.dumps({"type": "response_item", "payload": item}) + "\n")
        return file

    def event(self, kind: str, **fields: Any) -> None:
        self.write("event_msg", {"type": kind, **fields})

    def take(self, text: str) -> None:
        if not self.working:
            self.turn = str(uuid4())
            self.event("task_started", turn_id=self.turn)
            context = {"turn_id": self.turn, "model": self.model, "effort": self.effort}
            self.write("turn_context", context)
        content = [{"type": "text", "text": text}]
        self.event(
            "item_completed", item={"type": "UserMessage", "id": str(uuid4()), "content": content}
        )
        self.working = True
        if self.model == UNAVAILABLE:
            refused = f"The model `{self.model}` does not exist or you do not have access to it."
            error = {"message": refused}
            self.event(
                "task_complete",
                last_agent_message=None,
                error=error | {"codex_error_info": "model_not_found"},
            )
            self.working = False
        elif not text.startswith("work on"):
            helper = os.environ.get("QOQPIT_NATIVE_FIXTURE")
            remembered = (
                runpy.run_path(helper)["answer"](Path(self.file.name), text)
                if helper and self.file
                else None
            )
            self.answer(remembered or f"Echo: {text}", fresh_id=bool(remembered))

    def answer(self, words: str, *, fresh_id: bool = False) -> None:
        self.replies += 1
        content = [{"type": "Text", "text": words}]
        self.event(
            "item_completed",
            item={
                "type": "AgentMessage",
                "id": uuid4().hex if fresh_id else f"msg_{self.replies}",
                "content": content,
            },
        )
        usage = {
            "input_tokens": 60,
            "cached_input_tokens": 30,
            "cache_write_input_tokens": 20,
            "output_tokens": 5,
        }
        record = {
            "response_id": f"resp_{uuid4().hex}",
            "turn_id": self.turn,
            "model": self.model,
            "usage": usage,
        }
        self.write("token_usage_record", record)
        for _ in range(2):
            self.event("token_count", info={"last_token_usage": usage})
        self.event("task_complete", last_agent_message=words)
        self.working = False
        self.composer(f"• {words}")

    def interrupt(self) -> None:
        if self.working:
            self.event("turn_aborted", reason="interrupted")
            self.working = False
            self.composer("■ Conversation interrupted")

    def keys(self) -> Any:
        """Each message pasted and entered, and `None` for each Esc on its own."""
        pending, draft = b"", None
        while chunk := os.read(0, 4096):
            pending += chunk
            while pending:
                if pending.startswith(PASTE[0]):
                    if PASTE[1] not in pending:
                        break
                    text, _, pending = pending[len(PASTE[0]) :].partition(PASTE[1])
                    draft = text.decode()
                    self.composer(draft=draft)
                elif len(pending) > 1 and PASTE[0].startswith(pending):
                    break
                elif pending[0] in b"\r\n" and draft is not None:
                    submitted, draft, pending = draft, None, pending[1:]
                    yield submitted.strip()
                elif pending.startswith(b"\x1b"):
                    pending = pending[1:]
                    yield None
                else:
                    pending = pending[1:]

    def loading(self) -> None:
        show(
            "  >_ OpenAI Codex (v0.174.0)",
            f"     {self.folder}",
            RULE,
            "\u203a \x1b[2mAsk Codex to do anything\x1b[0m",
            RULE,
            "  ? for shortcuts",
        )
        time.sleep(0.3)

    def ask_trust(self, root: Path) -> bool:
        note = (
            "  Note: You\u2019re in a subdirectory of a Git project. Trusting will apply to the",
            "  repository root:",
            f"  {root}",
        )
        tty.setraw(0)
        chosen = 0
        while True:
            choices = [
                ("\x1b[1;7m\u203a " if at == chosen else "\x1b[0m  ") + text
                for at, text in enumerate(TRUST_CHOICES)
            ]
            show(
                "\x1b[2J\x1b[H  Folder access",
                f"  {self.folder}",
                *(note if root != self.folder else ()),
                *TRUST_QUESTION,
                *choices,
                "  enter continue · esc back · ^c quit",
            )
            keys = next(kept_keys(), b"")
            if keys in (b"\x1b[A", b"\x1b[B"):
                chosen = int(keys == b"\x1b[B")
            elif keys == b"\r" and chosen == 0:
                with (HOME / "config.toml").open("a", encoding="utf-8") as config:
                    config.write(f'\n[projects.{json.dumps(str(root))}]\ntrust_level = "trusted"\n')
                return True
            elif keys in (b"", b"\r", b"\x1b"):
                return False

    def review_hooks(self) -> bool:
        """Only `3. Continue without trusting` goes on, since it writes nothing."""
        tty.setraw(0)
        show("\x1b[2J\x1b[H" + HOOKS_REVIEW[0], *HOOKS_REVIEW[1:])
        return any(keys == b"3" for keys in kept_keys())

    def run(self) -> None:
        if not (
            (HOME / "auth.json").exists()
            or (HOME / "keyring.fixture").exists()
            or custom_provider()
            or os.environ.get("QOQPIT_NATIVE_FIXTURE")
        ):
            show("  Welcome to Codex", "> 1. Sign in with ChatGPT", "  Press enter to continue")
            os.read(0, 1)
            return
        self.loading()
        root = repository(self.folder)
        if root is not None and not trusted(root) and not self.ask_trust(root):
            return
        if os.environ.get("QOQPIT_FIXTURE_HOOKS_REVIEW") and not self.review_hooks():
            return
        sys.stdout.write("\x1b[2J\x1b[H")
        if self.resumed and os.environ.get("QOQPIT_FIXTURE_OPEN_ON_RESUME"):
            self.file = self.open()
        self.composer(f"  >_ Codex stand-in ({self.model})")
        for text in self.keys():
            if text is None:
                self.interrupt()
            elif text == "/exit":
                break
            elif text:
                self.take(text)
        show("To continue this session, run:", f"  codex resume {self.thread}")


class UnframedStandIn(StandIn):
    """Redraw the actual draft and take a turn only after Enter."""

    def __init__(self, path: str) -> None:
        super().__init__()
        self.key_log = Path(path)
        self.defer = os.environ.get("QOQPIT_FIXTURE_DEFERRED_TURN")
        self.deferred: list[str] = []
        self.model_picker = 0
        self.model_confirmations: list[str] = []
        self.chosen = ("fixture-model", "low")
        self.target = self.chosen
        self.model_enabled = bool(os.environ.get("QOQPIT_FIXTURE_MODEL_PICKER"))
        self.late_paste = float(os.environ.get("QOQPIT_FIXTURE_LATE_PASTE") or 0)

    def composer(self, *_above: str, draft: str | None = None) -> None:
        if draft is not None and len(draft) > 1000:
            draft = f"[Pasted Content {len(draft)} chars]"
        prompt = "Ask Codex to do anything" if draft is None else draft
        width = max(1, os.get_terminal_size(0).columns - 3)
        prompt_rows = [
            row[start : start + width]
            for row in prompt.split("\n")
            for start in range(0, max(1, len(row)), width)
        ]
        footer = "  ← for agents · ? for shortcuts" if draft is None else ""
        column = 3 if draft is None else 3 + len(prompt_rows[-1])
        rows = [f"\u203a {prompt_rows[0]}", *(f"  {row}" for row in prompt_rows[1:])]
        rows += ["", f"  {' '.join(self.chosen)} · /fixture/work · Standard", footer]
        history = ["\x1b[2m• \x1b[0m" + result for result in self.model_confirmations]
        if self.model_enabled:
            history.insert(0, "• Model changed to quoted low for this session only")
        rows = [*history, *rows]
        sys.stdout.write("\x1b[2J\x1b[999;1H" + "\r\n".join(rows) + f"\x1b[3A\x1b[{column}G")
        sys.stdout.flush()

    def presses(self) -> Iterator[bytes]:
        while key := os.read(0, 1):
            if key == PASTE[0][:1]:
                while not key.endswith(PASTE[1]) and (byte := os.read(0, 1)):
                    key += byte
            with self.key_log.open("a", encoding="utf-8") as file:
                file.write(key.hex() + "\n")
            if self.model_picker:
                self.choose_model(key)
            else:
                yield key

    def submit(self, draft: str) -> None:
        if draft == "/model" and self.model_enabled:
            self.picker(1)
        elif draft == self.defer:
            self.deferred.append(draft)
            self.composer()
        else:
            self.take(draft)

    def picker(self, step: int) -> None:
        self.model_picker = step
        title = (
            "Select Model and Effort"
            if step == 1
            else f"Select Reasoning Level for {self.target[0]}"
        )
        footer = "enter select · esc back" if step == 1 else "enter default · s session · esc back"
        show("\x1b[2J\x1b[H  " + title, f"\u203a 1. {self.target[0]}", "  " + footer)

    def choose_model(self, key: bytes) -> None:
        if key in (b"\r", b"\n") and self.model_picker == 1:
            self.picker(2)
        elif key == b"n" and self.model_picker == 1:
            self.target = ("fixture-alternate", "high")
            self.picker(1)
        elif key == b"x" or (key == b"s" and self.model_picker == 2):
            self.model_picker = 0
            if key == b"s":
                self.chosen = self.target
                model, effort = self.chosen
                self.model, self.effort = self.chosen
                self.model_confirmations.append(
                    f"Model changed to {model} {effort} for this session only"
                )
                self.event(
                    "thread_settings_applied",
                    thread_id=Path(self.file.name).stem[-36:] if self.file is not None else "",
                    thread_settings={"model": model, "reasoning_effort": effort},
                )
            self.target = self.chosen
            self.composer()

    def run(self) -> None:
        self.composer()
        approval, draft = False, None
        for key in self.presses():
            if key == b"\x10":
                approval = True
                self.event("task_started", turn_id=str(uuid4()))
                show(
                    "\x1b[2J\x1b[H  Would you like to run the following command?",
                    "  $ fixture-tool",
                    "\u203a 1. Yes, proceed (y)",
                    "  Press enter to confirm or esc to cancel",
                )
            elif approval:
                if key == b"y":
                    approval = False
                    self.event("task_complete", last_agent_message=None)
                    self.composer()
            elif key == b"\x15":
                draft = None
                self.composer()
            elif key == b"\x06" and self.deferred:
                self.take(self.deferred.pop(0))
            elif key == b"\x04" and draft is None:
                return
            elif key.startswith(PASTE[0]) and key.endswith(PASTE[1]):
                draft = key[len(PASTE[0]) : -len(PASTE[1])].decode()
                time.sleep(self.late_paste)
                self.composer(draft=draft)
            elif draft is not None and key in b"\r\n":
                self.submit(draft)
                draft = None


def main() -> None:
    if sys.argv[1:3] == ["debug", "models"]:
        sys.stdout.write(MODELS.read_text())
        return
    if sys.argv[1:3] == ["login", "status"]:
        login_status()
        return
    ctypes.CDLL(None).prctl(15, b"codex", 0, 0, 0)
    attributes = termios.tcgetattr(0) if os.isatty(0) else None
    if attributes is not None:
        tty.setcbreak(0)
    try:
        key_log = os.environ.get("QOQPIT_FIXTURE_UNFRAMED_KEYS")
        stand_in = UnframedStandIn(key_log) if key_log is not None else StandIn()
        stand_in.run()
    finally:
        if attributes is not None:
            termios.tcsetattr(0, termios.TCSADRAIN, attributes)


if __name__ == "__main__":
    main()
