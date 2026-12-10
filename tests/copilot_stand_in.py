import json
import os
import re
import runpy
import sys
import tty
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

MODEL = "fixture-native"
LOGIN_VARIABLE = "COPILOT_GITHUB_TOKEN"
LOGIN_SIGNAL = "github_pat_invented_copilot_login"
LOGIN_FILE = ".copilot/config.json"
SAVED_LOGIN = b'{"test":"remote-copilot-login"}\n'
RULE = "─" * 60
PROMPT = "\u276f"
COLLAPSE = 10
IDLE = "Interactive · Manual Approval · / commands · ? help"
SIGNED_OUT = "fixture-signed-out"
"""With this file in `COPILOT_HOME` the stand-in is not signed in: it sends no message, says so as
Copilot 1.0.124 does (`REFUSED`, `BANNER`), and `/login` signs it in."""
REFUSED = "✗ You must be logged in to send messages. Please run /login"
BANNER = "Please use /login to sign in to use Copilot"
NOTICE: list[str] = []
"""What the stand-in says above its box while it is not signed in."""
WORKING = "Working ctrl+c interrupt"
PERMISSION = (
    "╭─────────╮\n│ Do you want to run this command? │\n"
    "│ 1. Yes │\n│ esc to cancel · Esc to stop │\n╰─────────╯"
)
MODELS = {
    MODEL: ("Fixture native", ("low", "medium", "high"), "medium"),
    "fixture-other": ("Fixture other", ("none", "low", "medium", "high", "xhigh", "max"), "high"),
}
"""Each model's name, the efforts its picker offers and the one it starts at."""
PRICES = {MODEL: (200, 1000), "fixture-other": (10, 50), "blocked": (1, 5)}
"""Each model's price of input and output tokens, as Copilot's catalog gives it."""
TRUST_MODULE = Path(__file__).with_name("copilot_stand_in_trust.py")
TRUST = runpy.run_path(str(TRUST_MODULE))
SAID: list[str] = []
"""The lines Copilot shows for each change of the model or the effort."""
REACHED: list[int] = []
"""How far each row of the box has reached: Copilot writes spaces over what a shorter row
leaves of an earlier one, and a joined screen keeps them."""
EFFORTS = {
    "none": "None",
    "low": "Low",
    "medium": "Medium",
    "high": "High",
    "xhigh": "Extra High",
    "max": "Max",
}
PICKER_HINT = (
    "↑/↓ to navigate · ←/→ reasoning effort · tab context window · enter to select · esc to cancel"
)
USAGE = {
    "model": MODEL,
    "inputTokens": 60,
    "cacheReadTokens": 30,
    "cacheWriteTokens": 20,
    "outputTokens": 5,
    "reasoningEffort": "medium",
    "maxPromptTokens": 922_000,
}
COMPACTED = {"preCompactionTokens": 60, "postCompactionTokens": 16, "tokenLimit": 922_000}


def stand_in(folder: Path) -> Path:
    program = folder / "copilot"
    program.write_text(f"#!{sys.executable}\n" + Path(__file__).read_text())
    program.chmod(0o700)
    (folder / TRUST_MODULE.name).write_bytes(TRUST_MODULE.read_bytes())
    return program


def login() -> str:
    if not (Path.home() / ".require-copilot-login").exists():
        return "fixture"
    if os.environ.get(LOGIN_VARIABLE) == LOGIN_SIGNAL:
        return "carried"
    path = Path.home() / LOGIN_FILE
    return "saved" if path.is_file() and path.read_bytes() == SAVED_LOGIN else ""


def priced(id: str) -> dict[str, object]:
    given, output = PRICES[id]
    return {"billing": {"tokenPrices": {"inputPrice": given, "outputPrice": output}}}


def server() -> None:
    stream = sys.stdin.buffer
    header = stream.readline()
    stream.readline()
    call = json.loads(stream.read(int(header.split()[-1])))
    result: dict[str, object]
    if call["method"] == "auth.getStatus":
        result = {"isAuthenticated": bool(login())}
    else:
        assert call["method"] == "models.list"
        result = {
            "models": [
                *(
                    {"id": id, "name": name, "supportedReasoningEfforts": list(efforts)}
                    | priced(id)
                    for id, (name, efforts, _) in MODELS.items()
                ),
                {"id": "blocked", "policy": {"state": "disabled"}} | priced("blocked"),
            ]
        }
    response = json.dumps(
        {
            "jsonrpc": "2.0",
            "id": call["id"],
            "result": result,
        }
    ).encode()
    sys.stdout.buffer.write(f"Content-Length: {len(response)}\r\n\r\n".encode() + response)
    sys.stdout.buffer.flush()


def event(
    kind: str, data: dict[str, object], id: str | None = None, *, agent: str | None = None
) -> bytes:
    return (
        json.dumps(
            {
                "id": id or str(uuid4()),
                "type": kind,
                "data": data,
                "timestamp": datetime.now(UTC).isoformat(),
                **({"agentId": agent} if agent else {}),
            }
        )
        + "\n"
    ).encode()


ANSWER = "Release planning"


def option(name: str) -> str | None:
    arguments = sys.argv[1:]
    return arguments[arguments.index(name) + 1] if name in arguments else None


def answer_once() -> None:
    """Answer one question in prompt mode as Copilot's JSON events give it, with the words of
    `.copilot-fixture-answer` or else `ANSWER`, keeping the reply's usage record in the log of
    the conversation `--session-id` names and noting the arguments, the folder and whether a
    process may be started in `.copilot-question-asked`; with `.copilot-fixture-answer-fails`,
    the conversation ends with an error instead."""
    home = Path(os.environ.get("COPILOT_HOME") or Path.home() / ".copilot")
    conversation = option("--session-id") or str(uuid4())
    spawn = os.environ.get("COPILOT_ALLOW_PROCESS_SPAWN")
    asked = {"arguments": sys.argv[1:], "folder": str(Path.cwd()), "spawn": spawn}
    (Path.home() / ".copilot-question-asked").write_text(json.dumps(asked))
    log = home / "session-state" / conversation / "events.jsonl"
    log.parent.mkdir(parents=True, exist_ok=True)
    if (Path.home() / ".copilot-fixture-answer-fails").exists():
        sys.stdout.buffer.write(event("session.error", {"message": "Rate limit exceeded"}))
        sys.exit(1)
    log.write_bytes(event("session.usage_record", {"usage": USAGE | {"model": option("--model")}}))
    answer = Path.home() / ".copilot-fixture-answer"
    text = answer.read_text() if answer.exists() else ANSWER
    said = event("assistant.message", {"messageId": "m-1", "content": text})
    sys.stdout.buffer.write(said + json.dumps({"type": "result", "exitCode": 0}).encode() + b"\n")


def wrapped(line: str, width: int) -> list[str]:
    """The rows Copilot draws a line in: broken at a space, which it leaves out, and inside a
    word longer than the row; spaces at the end of the line stay."""
    rows, row = [], ""
    for word in re.findall(r" *[^ ]+| +\Z", line) or [""]:
        if row and len(row) + len(word) > width:
            rows.append(row)
            row = ""
        row += word.lstrip(" ") if not row and rows else word
        while len(row) > width:
            rows.append(row[:width])
            row = row[width:]
    return [*rows, row]


def draw(footer: str = IDLE, draft: str = "") -> None:
    lines = draft.split("\n")
    if len(lines) > COLLAPSE:
        lines = [f"[Paste #1 - {len(lines)} lines]"]
    size = os.get_terminal_size(0)
    rows = [row for line in lines for row in wrapped(line, size.columns - 5)]
    # The cursor takes an empty row after a last row that fills the box.
    rows += [""] * (len(rows[-1]) == size.columns - 5)
    # The box grows to about half the terminal's height and then shows only its last rows.
    shown = rows[-max(3, (size.lines - 4) // 2) :]
    REACHED[: len(shown)] = [max([len(row), *REACHED[at : at + 1]]) for at, row in enumerate(shown)]
    composed = "\r\n  ".join(row.ljust(reach) for row, reach in zip(shown, REACHED, strict=False))
    said = "".join(SAID + NOTICE)
    # Copilot leaves the cursor right after the text.
    last = said.count("\n") + 1 + len(shown)
    cursor = f"\x1b[{last};{len(shown[-1]) + 3}H"
    body = (
        PERMISSION.replace("\n", "\r\n")
        if footer == PERMISSION
        else f"{said}{RULE}\r\n{PROMPT} {composed}\r\n{RULE}\r\n{footer}{cursor}"
    )
    sys.stdout.write("\x1b[2J\x1b[H" + body)
    sys.stdout.flush()


class Fixture:
    def __init__(self) -> None:
        flag = next(arg for arg in sys.argv[1:] if arg.startswith(("--session-id=", "--resume=")))
        self.id = flag.partition("=")[2]
        home = Path(os.environ.get("COPILOT_HOME") or Path.home() / ".copilot")
        self.replace_paste = home / "replace-next-paste"
        self.signed_out = home / SIGNED_OUT
        self.log = home / "session-state" / self.id / "events.jsonl"
        self.log.parent.mkdir(parents=True, exist_ok=True)
        self.mode = IDLE
        self.request = "request1"
        arguments = sys.argv[1:]
        self.profile = ""
        if "--agent" in arguments:
            path = Path(arguments[arguments.index("--add-dir") + 1]) / ".github" / "agents"
            self.profile = (
                path / f"{arguments[arguments.index('--agent') + 1]}.agent.md"
            ).read_text()
        effort, self.model = "--reasoning-effort", MODEL
        self.effort = arguments[arguments.index(effort) + 1] if effort in arguments else "medium"
        self.picking: str | None = None
        self.shown_effort = ""
        kind = "session.resume" if flag.startswith("--resume=") else "session.start"
        self.write(kind, {"sessionId": self.id})

    def write(self, kind: str, data: dict[str, object]) -> None:
        with self.log.open("ab") as log:
            log.write(event(kind, data))

    def prompt(self, text: str) -> None:
        if self.signed_out.exists():
            if text == "/login":
                self.signed_out.unlink()
            NOTICE[:] = [] if text == "/login" else [f"{REFUSED}\r\n", f"{BANNER}\r\n"]
            draw()
            return
        if text.startswith("/model"):
            self.command(text.removeprefix("/model").split())
            return
        if text == "/compact":
            attempt: dict[str, object] = {"compactionAttemptId": str(uuid4())}
            self.write("session.compaction_start", attempt)
            self.write("session.compaction_complete", {**attempt, "success": True, **COMPACTED})
            draw()
            return
        self.write("user.message", {"content": text})
        self.write("assistant.turn_start", {})
        if text in {"work", "permission"}:
            self.mode = WORKING if text == "work" else PERMISSION
            if text == "permission":
                self.write("permission.requested", {"requestId": self.request})
        else:
            if text == "show instructions":
                text = self.profile.split("---", 2)[-1].strip().splitlines()[0]
            elif text == "show profile":
                text = self.profile.partition("\n---\n")[2].strip()
            usage = USAGE | {"model": self.model, "reasoningEffort": self.effort}
            self.write("session.usage_record", {"usage": usage})
            helper = os.environ.get("QOQPIT_NATIVE_FIXTURE")
            remembered = runpy.run_path(helper)["answer"](self.log, text) if helper else None
            self.write("assistant.message", {"content": remembered or f"Echo: {text}"})
            self.write("assistant.turn_end", {})
        draw(self.mode)

    def command(self, words: list[str]) -> None:
        """`/model --session <id>` sets the model for this session at its own effort; `/model`
        opens the picker, where the row of the model searched for takes ←/→ for its effort and
        Enter keeps both for this session."""
        if words[:1] == ["--session"] and len(words) == 2 and words[1] in MODELS:
            if not os.environ.get("QOQPIT_FIXTURE_COPILOT_IGNORES_MODEL"):
                self.choose(words[1], MODELS[words[1]][2])
            draw()
        elif not words:
            self.picking, self.shown_effort = "", ""
            self.draw_picker()

    def choose(self, model: str, effort: str) -> None:
        """Copilot shows the change and logs it; with `QOQPIT_FIXTURE_COPILOT_LOG_LATER` it only
        shows it, as before the first message, when it keeps no log yet."""
        old = self.model
        self.model, self.effort = model, effort
        shown = f"{MODELS[old][0]} to GitHub Copilot • {MODELS[model][0]} ({EFFORTS[effort]})"
        SAID.append(f"● Model changed from {shown}  ┃\r\n  for this session  ┃\r\n")
        if not os.environ.get("QOQPIT_FIXTURE_COPILOT_LOG_LATER"):
            change: dict[str, object] = {"previousModel": old, "newModel": model}
            self.write("session.model_change", {**change, "reasoningEffort": effort})

    def searched(self) -> str | None:
        found = [id for id in MODELS if self.picking and self.picking in id]
        return found[0] if found else None

    def draw_picker(self) -> None:
        model = self.searched()
        if model is None:
            row = "\u276f Copilot Fusion (default) ✓     ← Standard →"
        else:
            name, _, start = MODELS[model]
            current = self.effort if model == self.model else start
            self.shown_effort = self.shown_effort or current
            row = f"\u276f {name:<30} 200K       ← {EFFORTS[self.shown_effort]} →"
        search = self.picking or "Search models…"
        body = [
            " Session only. Use `/config model` for future sessions.",
            "                                  Context    Reasoning",
            row,
            RULE,
            f"\u276f  {search}",
            RULE,
            PICKER_HINT,
        ]
        sys.stdout.write("\x1b[2J\x1b[H" + "\r\n".join(body))
        sys.stdout.flush()

    def pick(self, chunk: bytes) -> None:
        model = self.searched()
        if chunk == b"\x1b":
            self.picking = "" if self.picking else None
        elif chunk in (b"\x1b[C", b"\x1b[D") and model is not None:
            efforts = MODELS[model][1]
            at = efforts.index(self.shown_effort) + (1 if chunk == b"\x1b[C" else -1)
            self.shown_effort = efforts[min(max(at, 0), len(efforts) - 1)]
        elif chunk == b"\r" and model is not None:
            self.choose(model, self.shown_effort)
            self.picking = None
        elif chunk.startswith(b"\x1b[200~"):
            self.picking = chunk.removeprefix(b"\x1b[200~").removesuffix(b"\x1b[201~").decode()
            self.shown_effort = ""
        if self.picking is None:
            draw()
        else:
            self.draw_picker()

    def interrupt(self) -> None:
        self.write("abort", {"reason": "user_initiated"})
        if self.mode == PERMISSION:
            self.write(
                "permission.completed",
                {
                    "requestId": self.request,
                    "result": {"kind": "cancelled"},
                },
            )
        self.write("assistant.turn_end", {})
        self.mode = IDLE
        draw()

    def interact(self) -> None:
        tty.setraw(sys.stdin.fileno())
        if TRUST["asks"](str(Path.cwd())) and not self.trusted():
            return
        draw()
        pending = b""
        while chunk := os.read(sys.stdin.fileno(), 4096):
            if self.picking is not None:
                self.pick(chunk)
            elif chunk in {b"\x03", b"\x1b"} and self.mode != IDLE:
                self.interrupt()
            elif chunk == b"\x04":
                self.write("session.shutdown", {})
                return
            elif chunk == b"\x15" and self.mode == IDLE:
                pending = b""
                draw()
            else:
                pending += chunk
                if b"\x1b[201~" in pending:
                    pending = self.pasted(pending)
                if b"\r" in pending:
                    self.prompt(
                        pending.removesuffix(b"\r")
                        .replace(b"\x1b[200~", b"")
                        .replace(b"\x1b[201~", b"")
                        .decode()
                    )
                    pending = b""

    def trusted(self) -> bool:
        """Ask whether to trust the folder, as Copilot does there, until it is answered."""
        question = TRUST["TrustQuestion"](str(Path.cwd()))
        question.reported()
        answer = None
        while answer is None:
            sys.stdout.write(question.draw())
            sys.stdout.flush()
            chunk = os.read(sys.stdin.fileno(), 4096)
            answer = question.take(chunk) if chunk else False
        return bool(answer)

    def pasted(self, pending: bytes) -> bytes:
        if self.mode != IDLE:
            return pending
        content, end, rest = pending.rpartition(b"\x1b[201~")
        if self.replace_paste.exists():
            content = self.replace_paste.read_bytes()
            self.replace_paste.unlink()
            pending = b"\x1b[200~" + content + end + rest
        draft = content.replace(b"\x1b[200~", b"").replace(b"\x1b[201~", b"").decode()
        draw(draft=draft)
        return pending


if __name__ == "__main__":
    assert "GH_TOKEN" not in os.environ
    if "--server" in sys.argv:
        server()
    elif "-p" in sys.argv:
        answer_once()
    else:
        identity = login()
        if not identity:
            sys.exit("Sign in to the GitHub Copilot fixture.")
        if identity != "fixture":
            (Path.home() / ".copilot-test-identity").write_text(identity)
        Fixture().interact()
