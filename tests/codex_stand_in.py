"""A stand-in for Codex in the codex plugin's tests.

`codex debug models` prints `fixtures/codex/models.json`. Otherwise it takes what the plugin
gives Codex (`resume <id>`, `fork <id>`, which begins a new rollout with the forked one's lines,
`--model`, `-c developer_instructions=...`) and draws its message
box. It first draws the empty box Codex shows while it loads. Without `$CODEX_HOME/auth.json`
it asks the person to sign in and waits until the file is there. In a Git folder its
`config.toml` does not trust it asks whether to trust the repository's root, in Codex's words,
and keeps the answer there; a folder outside any Git repository is not asked about. With
`QOQPIT_FIXTURE_HOOKS_REVIEW` it then asks to review its hooks until they are trusted: Enter on
`Trust all and continue` keeps their trust in `config.toml`, and `3` or Esc continues without
it; set to `variant`, the review is in other words. Keys typed into either question are kept in
`$CODEX_HOME/fixture-keys` (`codex_stand_in_questions.py`). It keeps
its session file where Codex keeps it, opened at the first message and held open, in the shapes
Codex 0.174.0 writes.
`/model` opens the picker of `codex_stand_in_picker.py`.
It answers each message with `Echo: <message>`, works on a message that begins with `work on`
until Esc, refuses every message for the model `model-luna`, which the account does not offer,
and ends on `/exit`.
"""

import ctypes
import json
import os
import re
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
CHOOSING_KEYS = {b"\x1b": "escape", b"\r": "enter", b"\n": "enter", b"s": "s"}
PIECES = re.compile(r" +|[^ ]*?\w-(?=\w)|[^ ]+")


def show(*lines: str) -> None:
    sys.stdout.write("\r\n".join(lines) + "\r\n")
    sys.stdout.flush()


def wrapped(text: str, width: int) -> list[str]:
    """The rows Codex draws a draft in: a line broken where its next word, or the next part of
    a hyphenated word, does not fit, the spaces there left out, and a longer word cut."""
    rows = []
    for line in text.split("\n"):
        row = gap = ""
        for piece in PIECES.findall(line):
            if piece.startswith(" "):
                gap = piece
                continue
            if row and len(row) + len(gap) + len(piece) > width:
                rows.append(row)
                row = gap = ""
            row, gap = row + gap + piece, ""
            while len(row) > width:
                rows.append(row[:width])
                row = row[width:]
        rows.append(row)
    return rows


def option(name: str) -> str | None:
    arguments = sys.argv[1:]
    return arguments[arguments.index(name) + 1] if name in arguments else None


def settings() -> dict[str, Any]:
    """`config.toml` with the `-c` values given at the start, as Codex reads them."""
    config = HOME / "config.toml"
    kept = tomllib.loads(config.read_text()) if config.exists() else {}
    given = [value for flag, value in zip(sys.argv[1:], sys.argv[2:], strict=False) if flag == "-c"]
    return kept | {key: value for entry in given for key, value in tomllib.loads(entry).items()}


def instructions() -> str | None:
    given = [value for value in sys.argv[1:] if value.startswith("developer_instructions=")]
    return tomllib.loads(given[0])["developer_instructions"] if given else None


QUESTIONS = runpy.run_path(str(Path(__file__).with_name("codex_stand_in_questions.py")))
PICKER = runpy.run_path(str(Path(__file__).with_name("codex_stand_in_picker.py")))
COMPACT = runpy.run_path(str(Path(__file__).with_name("codex_stand_in_compact.py")))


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
        self.choosing: Any = None

    def composer(self, *above: str, draft: str | None = None) -> None:
        if draft is not None and len(draft) > 1000:
            draft = f"[Pasted Content {len(draft)} chars]"
        width = max(1, os.get_terminal_size(0).columns - 3)
        rows = (
            ["\x1b[2mAsk Codex to do anything\x1b[0m"] if draft is None else wrapped(draft, width)
        )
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
        day, moment = now.strftime("%Y/%m/%d"), now.strftime("%Y-%m-%dT%H-%M-%S")
        made = HOME / "sessions" / day / f"rollout-{moment}-{self.thread}.jsonl"
        path = earlier[0] if earlier else made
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
            if sys.argv[1:2] == ["fork"]:
                [original] = (HOME / "sessions").glob(f"*/*/*/rollout-*-{sys.argv[-1]}.jsonl")
                file.writelines(original.read_text().splitlines(keepends=True)[1:])
        return file

    def event(self, kind: str, **fields: Any) -> None:
        self.write("event_msg", {"type": kind, **fields})

    def take(self, text: str) -> None:
        if text == "/compact":
            COMPACT["compact"](self)
            return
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
        COMPACT["count"](self, usage)
        self.event("task_complete", last_agent_message=words)
        self.working = False
        self.composer(f"• {words}")

    def interrupt(self) -> None:
        if self.working:
            self.event("turn_aborted", reason="interrupted")
            self.working = False
            self.composer("■ Conversation interrupted")

    def keys(self) -> Any:
        """Each message pasted and entered, `None` for each Esc on its own, and while the
        `/model` picker is open `("key", name)` for each key it takes."""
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
                elif self.choosing is not None and pending[:3] in (b"\x1b[A", b"\x1b[B"):
                    key, pending = pending[:3], pending[3:]
                    yield ("key", "up" if key == b"\x1b[A" else "down")
                elif self.choosing is not None and pending[:1] in CHOOSING_KEYS:
                    key, pending = pending[:1], pending[1:]
                    yield ("key", CHOOSING_KEYS[key])
                elif pending.startswith(b"\x1b"):
                    pending = pending[1:]
                    yield None
                else:
                    pending = pending[1:]

    def pick(self, key: str) -> None:
        screen, choice = self.choosing.press(key)
        if screen is not None:
            show(*screen)
            return
        self.choosing, said = None, []
        if choice is not None:
            self.model, self.effort, session = choice
            confirmed = f"Model changed to {self.model} {self.effort}"
            if session and self.file is not None:
                settings = {"model": self.model, "reasoning_effort": self.effort}
                self.event(
                    "thread_settings_applied", thread_id=self.thread, thread_settings=settings
                )
            if not session:
                PICKER["save_default"](HOME, self.model, self.effort)
            said = ["\x1b[2m• \x1b[0m" + confirmed + (" for this session only" if session else "")]
        sys.stdout.write("\x1b[2J\x1b[H")
        self.composer(f"  >_ Codex stand-in ({self.model})", *said)

    def loading(self) -> None:
        if not (
            (HOME / "auth.json").exists()
            or (HOME / "keyring.fixture").exists()
            or custom_provider()
            or os.environ.get("QOQPIT_NATIVE_FIXTURE")
        ):
            show("  Welcome to Codex", "> 1. Sign in with ChatGPT", "  Press enter to continue")
            while not (HOME / "auth.json").exists():
                time.sleep(0.1)
            sys.stdout.write("\x1b[2J\x1b[H")
        show(
            "  >_ OpenAI Codex (v0.174.0)",
            f"     {self.folder}",
            RULE,
            "\u203a \x1b[2mAsk Codex to do anything\x1b[0m",
            RULE,
            "  ? for shortcuts",
        )
        time.sleep(0.3)

    def run(self) -> None:
        self.loading()
        if not QUESTIONS["answered"](self.folder):
            return
        sys.stdout.write("\x1b[2J\x1b[H")
        if self.resumed and os.environ.get("QOQPIT_FIXTURE_OPEN_ON_RESUME"):
            self.file = self.open()
        self.composer(f"  >_ Codex stand-in ({self.model})")
        for text in self.keys():
            if isinstance(text, tuple):
                self.pick(text[1])
            elif text == "/model" and not self.working:
                self.choosing = PICKER["Picker"](PICKER["listed"](MODELS), self.model, self.effort)
                show(*self.choosing.open())
            elif text is None:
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
        self.title: list[str] = []

    def composer(self, *_above: str, draft: str | None = None) -> None:
        if draft is not None and len(draft) > 1000:
            draft = f"[Pasted Content {len(draft)} chars]"
        prompt = "Ask Codex to do anything" if draft is None else draft
        width = max(1, os.get_terminal_size(0).columns - 3)
        prompt_rows = wrapped(prompt, width)
        hints = "  ← for agents · ? for shortcuts"
        footer = "" if draft is not None else hints if len(hints) <= width else "  ← for agents"
        column = 3 if draft is None else 3 + len(prompt_rows[-1])
        rows = [f"\u203a {prompt_rows[0]}", *(f"  {row}" for row in prompt_rows[1:])]
        status = " · ".join([" ".join(self.chosen), "/fixture/work", "Standard", *self.title])
        status_rows = [f"  {row}" for row in wrapped(status, width + 1)]
        rows += ["", *status_rows, footer]
        history = ["\x1b[2m• \x1b[0m" + result for result in self.model_confirmations]
        if self.model_enabled:
            history.insert(0, "• Model changed to quoted low for this session only")
        rows = [*history, *rows]
        up = len(status_rows) + 2
        sys.stdout.write("\x1b[2J\x1b[999;1H" + "\r\n".join(rows) + f"\x1b[{up}A\x1b[{column}G")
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
            # Codex names the conversation in its status line after the first exchange.
            self.title = [title] if (title := os.environ.get("QOQPIT_FIXTURE_TITLE")) else []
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
