import json
import os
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
IDLE = "Interactive · Manual Approval · / commands · ? help"
WORKING = "Working ctrl+c interrupt"
PERMISSION = (
    "╭─────────╮\n│ Do you want to run this command? │\n"
    "│ 1. Yes │\n│ esc to cancel · Esc to stop │\n╰─────────╯"
)
USAGE = {
    "model": MODEL,
    "inputTokens": 60,
    "cacheReadTokens": 30,
    "cacheWriteTokens": 20,
    "outputTokens": 5,
    "reasoningEffort": "medium",
}


def stand_in(folder: Path) -> Path:
    program = folder / "copilot"
    program.write_text(f"#!{sys.executable}\n" + Path(__file__).read_text())
    program.chmod(0o700)
    return program


def login() -> str:
    if not (Path.home() / ".require-copilot-login").exists():
        return "fixture"
    if os.environ.get(LOGIN_VARIABLE) == LOGIN_SIGNAL:
        return "carried"
    path = Path.home() / LOGIN_FILE
    return "saved" if path.is_file() and path.read_bytes() == SAVED_LOGIN else ""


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
                {"id": MODEL, "name": "Fixture native"},
                {"id": "blocked", "policy": {"state": "disabled"}},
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


def draw(footer: str = IDLE, draft: str = "") -> None:
    composed = "\r\n  ".join(draft.split("\n"))
    body = (
        PERMISSION.replace("\n", "\r\n")
        if footer == PERMISSION
        else f"{RULE}\r\n{PROMPT} {composed}\r\n{RULE}\r\n{footer}"
    )
    sys.stdout.write("\x1b[2J\x1b[H" + body)
    sys.stdout.flush()


class Fixture:
    def __init__(self) -> None:
        flag = next(arg for arg in sys.argv[1:] if arg.startswith(("--session-id=", "--resume=")))
        self.id = flag.partition("=")[2]
        home = Path(os.environ.get("COPILOT_HOME") or Path.home() / ".copilot")
        self.replace_paste = home / "replace-next-paste"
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
        kind = "session.resume" if flag.startswith("--resume=") else "session.start"
        self.write(kind, {"sessionId": self.id})

    def write(self, kind: str, data: dict[str, object]) -> None:
        with self.log.open("ab") as log:
            log.write(event(kind, data))

    def prompt(self, text: str) -> None:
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
            self.write("session.usage_record", {"usage": USAGE})
            helper = os.environ.get("QOQPIT_NATIVE_FIXTURE")
            remembered = runpy.run_path(helper)["answer"](self.log, text) if helper else None
            self.write("assistant.message", {"content": remembered or f"Echo: {text}"})
            self.write("assistant.turn_end", {})
        draw(self.mode)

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
        draw()
        pending = b""
        while chunk := os.read(sys.stdin.fileno(), 4096):
            if chunk in {b"\x03", b"\x1b"} and self.mode != IDLE:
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
    else:
        identity = login()
        if not identity:
            sys.exit("Sign in to the GitHub Copilot fixture.")
        if identity != "fixture":
            (Path.home() / ".copilot-test-identity").write_text(identity)
        Fixture().interact()
