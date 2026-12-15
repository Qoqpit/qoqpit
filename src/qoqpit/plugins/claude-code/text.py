"""Read Claude Code's terminal and transcript text."""

import json
import re
from collections.abc import Iterator
from contextlib import suppress
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any, Protocol
from uuid import UUID, uuid5

import anyio

from qoqpit.plugin_api import (
    Attachment,
    ConversationEvent,
    EventImage,
    InputPosition,
    JoinedScreen,
    Place,
    TerminalKeys,
    WaitingFor,
    event_image,
    wrapped_rows_match,
)

MOVES = ("SessionStart", "Kept")
PASTED = re.compile(
    r'\n*<pasted_content id="([^"]*)">\n(.*?)\n</pasted_content id="\1">\n?', re.DOTALL
)
ESCAPED = re.compile(r"<\\(/?)pasted_content(?![\w-])")
NOISE = re.compile(
    r"<(system-reminder|task-notification|agent-message|cross-session-message|"
    r"(?:local-)?command-[\w-]+|bash-[\w-]+)(?=[\s/>])(?:[^>]*?/>|[^>]*>.*?</\1>)",
    re.DOTALL,
)
NOTICE_BY_ORIGIN = {
    "scheduled": "Scheduled prompt.",
    "task_notification": "Background task notification.",
    "peer": "Message from another session.",
}
CHANNEL = re.compile(r'<channel source="qoqpit"[^>]*>\n(.*)\n</channel>', re.DOTALL)
"""How Claude Code records a message the cockpit pushed through its channel (`channel_server.py`):
the message in a tag, which is not a notice but the message itself."""
INTERRUPTED = "[Request interrupted by user"
FOOTERS = ("Enter to confirm", "Esc to cancel", "Esc to exit", "Esc to close")
"""What the last lines of the screen show while Claude Code asks a question."""
AUTO_MODE = (
    "Make auto mode your default permission mode?",
    "Yes, set auto mode as my default permission mode",
    "No, keep manual mode",
)
CODES = re.compile(rb"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|.)")
END_CURSOR = re.compile(
    rb"\x1b\[7m(?:\x1b\[[0-9;]*m)* (?:\x1b\[0m)? *(?:\x1b\[[0-9;]*m)*(?=\r?\n|\Z)"
)
HINT = re.compile(
    rb"(\xe2\x9d\xaf(?: |\xc2\xa0))\x1b\[2m[^\x1b\r\n]*\x1b\[(?:0|22)?m(?= *(?:\r?\n|\Z))"
)
"""The dimmed hint, `Try "…"`, that an empty input box of a fresh conversation shows."""
COLLAPSED = re.compile(r"\[Pasted text #\d+(?: \+(\d+) lines?)?\]")
"""A long paste as the input box shows it: with the lines after its first, or without them."""
PLACEHOLDERS = re.compile(r"(?:\[Image #\d+\]|\[Pasted text #\d+(?: \+\d+ lines?)?\]| )+")
"""A draft of nothing but pictures and collapsed pastes: a picture's path typed first is
shown as `[Image #1]`, and what follows it as a paste."""
PATH_START = ("/", "~", "'")
"""How the path of a picture given with a message begins, quoted or not."""
HIDDEN_ABOVE = re.compile(r"─+ ↑ (\d+) more(?: .*)? ─+")
"""The top border of the input box once a tall draft has scrolled rows out of view above, with
the title Claude Code may write after the count."""
TITLED = re.compile(r".* ─+")
"""The top border with a title Claude Code writes into it (` what was asked… ─`): a border
only right above the prompt row."""
ROW_MARGIN = 4
"""The input box's rows hold the terminal's width less four columns."""
SIGN_IN = re.compile(r"\brun /login\b", re.IGNORECASE)
"""What Claude Code adds to the error it gives for a login that is missing or no longer valid:
`Not logged in · Please run /login`, `Invalid API key · Please run /login`."""
LOGIN_METHOD = "Select login method"
"""The question Claude Code asks at its start while it is not signed in."""
SIGNED_OUT = (
    "Sign in on {place}: run /login in Claude Code's terminal. "
    "Messages sent meanwhile wait until then."
)


def person_text(text: str) -> str:
    """What the person wrote, from the transcript, which wraps a long paste in tags and
    escapes the person's own text that looks like them."""
    text = PASTED.sub(lambda match: match[2], text)
    return ESCAPED.sub(r"<\1pasted_content", text).strip()


def question_on(screen: bytes) -> WaitingFor | None:
    """What a question Claude Code shows on the screen waits for, if it shows one."""
    raw = screen.replace(b"\r", b"").split(b"\n")
    lines = [" ".join(CODES.sub(b" ", line).decode(errors="replace").split()) for line in raw]
    # Compared without case: Claude Code changes it between versions (`enter to confirm`).
    lines = [line.casefold() for line in lines if line]
    if any(LOGIN_METHOD.casefold() in line for line in lines):
        return "login"
    title, yes, no = (text.casefold() for text in AUTO_MODE)
    if title in lines and [line.removeprefix("\u276f ") for line in lines[-2:]] == [yes, no]:
        return "permission"
    if not any(footer.casefold() in line for line in lines[-3:] for footer in FOOTERS):
        return None
    return "permission" if any("trust" in line for line in lines[-15:]) else "question"


def box_text(screen: bytes) -> str | None:
    view = box_view(screen)
    return None if view is None else view[0]


def box_view(screen: bytes) -> tuple[str, int | None, int] | None:
    """The draft the input box shows, the number of its rows scrolled out of view above it
    (None while it shows them all), and the width of the terminal."""
    if question_on(screen):
        return None
    bare = HINT.sub(rb"\1", END_CURSOR.sub(b"", screen))
    rows = CODES.sub(b"", bare).decode(errors="replace").splitlines()
    borders = [
        at
        for at, row in enumerate(rows)
        if set(row.strip()) == {"─"}
        or HIDDEN_ABOVE.fullmatch(row.strip())
        or (TITLED.fullmatch(row.rstrip()) and "".join(rows[at + 1 : at + 2]).startswith("\u276f"))
    ]
    match borders[-2:]:
        case [top, bottom] if bottom > top + 1 and not "".join(rows[bottom + 5 :]).strip():
            first, *continued = rows[top + 1 : bottom]
            width = len(rows[bottom].rstrip())
            if hidden := HIDDEN_ABOVE.fullmatch(rows[top].strip()):
                shown = "\n".join(row.removeprefix("  ") for row in [first, *continued])
                return shown, int(hidden[1]), width
            if first.lstrip().startswith("\u276f"):
                first = first.lstrip().removeprefix("\u276f")
                if first.startswith((" ", "\xa0")):
                    first = first[1:]
                rest = (row.removeprefix("  ") for row in continued)
                return "\n".join([first, *rest]), None, width
    return None


class StartTiming(Protocol):
    @property
    def settle(self) -> float: ...
    @property
    def start(self) -> float: ...
    @property
    def read_timeout(self) -> float: ...


async def box_drawn(place: Place, terminal: str, started: datetime, timing: StartTiming) -> None:
    """Wait, from the settle time after `SessionStart` to the end of the start time, until
    Claude Code draws its input box or asks a question: it runs its start hooks and its status
    line before it draws the box, and nothing is typed while the box is not there."""
    since = (datetime.now(UTC) - started).total_seconds()
    await anyio.sleep(max(0.0, timing.settle - since))
    keys = TerminalKeys(place, terminal, timing.read_timeout)
    await keys.until(drawn, timing.start - max(since, timing.settle))


def drawn(screen: bytes) -> bool:
    return box_view(screen) is not None or question_on(screen) is not None


async def composer(client: Attachment, expected: str | None) -> str | None:
    if expected is not None and isinstance(client, JoinedScreen):
        screen = await client.read_joined()
    else:
        screen = await client.read()
    view = box_view(screen)
    if view is None:
        return None
    draft, hidden, width = view
    if expected and draft:
        if hidden is None and draft_matches(draft, expected):
            return expected
        if hidden is not None and tail_matches(draft, expected, hidden, width - ROW_MARGIN):
            return expected
    return draft


def draft_matches(draft: str, expected: str) -> bool:
    shown = draft.rstrip(" ")
    if summary := COLLAPSED.fullmatch(shown):
        return expected.count("\n") == int(summary[1] or 0)
    if "[Image #" in shown and PLACEHOLDERS.fullmatch(shown):
        # The message begins with a picture's path, which the box shows as the picture.
        pasted = [int(lines or 0) for lines in COLLAPSED.findall(shown)]
        return expected.lstrip().startswith(PATH_START) and all(
            lines <= expected.count("\n") for lines in pasted
        )
    return wrapped_rows_match(draft, expected, padded=True)


def tail_matches(shown: str, expected: str, hidden: int, room: int) -> bool:
    """A box scrolled to its end shows the last rows of the draft and says how many rows are
    out of view above: both must be those of `expected` drawn at this width."""
    rows = [row.rstrip(" ") for line in expected.split("\n") for row in wrapped(line, room)]
    visible = [row.rstrip(" ") for row in shown.split("\n")]
    return room > 0 and hidden > 0 and rows[hidden:] == visible


def wrapped(line: str, room: int) -> list[str]:
    """The rows Claude Code draws a line in: filled up to a space, which it leaves out, and
    broken inside a word longer than the row. The space left out after a row that was full
    still takes the first column of the next one."""
    rows, row, lead = [], "", 0
    for word in re.findall(r" *[^ ]+", line) or [""]:
        if row and lead + len(row) + len(word) > room:
            lead = int(lead + len(row) == room)
            rows.append(row)
            row = ""
        row += word.lstrip(" ") if not row and rows else word
        while lead + len(row) > room:
            rows.append(row[: room - lead])
            row, lead = row[room - lead :], 0
    return [*rows, row]


def followed(record: bytes) -> bytes:
    """What a launch made again keeps of the earlier launch's record: the transcript it
    followed and when it last heard, and none of the state of a program that has ended."""
    kept: dict[str, Any] = {}
    for line in map(parse, record.split(b"\n")[:-1]):
        if isinstance(line.get("transcript"), str) and (line.get("event") in MOVES or not kept):
            kept = {key: line.get(key) for key in ("transcript", "conversation")}
        kept = kept and kept | {"event": "Kept", "at": line.get("at")}
    return json.dumps(kept).encode() + b"\n" if kept else b""


def parse(line: bytes) -> dict[str, Any]:
    with suppress(ValueError):
        return value if isinstance(value := json.loads(line), dict) else {}
    return {}


def moment(value: object) -> datetime:
    if isinstance(value, int | float):
        return datetime.fromtimestamp(value, UTC)
    with suppress(ValueError, TypeError):
        return datetime.fromisoformat(str(value))
    return datetime.now(UTC)


UNKNOWN_COMMAND = re.compile(r"Unknown command: (/[^\s]+)")


def command_warning(entry: dict[str, Any], conversation: str | None) -> str | None:
    if (
        not conversation
        or entry.get("sessionId") != conversation
        or entry.get("type") != "system"
        or entry.get("subtype") != "informational"
        or entry.get("level") != "warning"
        or entry.get("isMeta") is not False
        or entry.get("isSidechain") is not False
    ):
        return None
    content = entry.get("content")
    return content if isinstance(content, str) else None


def command_rejection(
    entry: dict[str, Any], conversation: str | None, position: InputPosition | None
) -> ConversationEvent | None:
    warning = command_warning(entry, conversation)
    uuid, stamp = entry.get("uuid"), entry.get("timestamp")
    if warning is None or not isinstance(uuid, str) or not isinstance(stamp, str):
        return None
    if (match := UNKNOWN_COMMAND.fullmatch(warning)) is None:
        return None
    with suppress(ValueError):
        at = datetime.fromisoformat(stamp)
        if at.tzinfo is not None:
            return ConversationEvent(
                uuid, "command-result", at, match[1], error=True, position=position, result=warning
            )
    return None


def with_arguments(
    rejection: ConversationEvent, entry: dict[str, Any], conversation: str | None
) -> ConversationEvent | None:
    """The rejection joined with the warning Claude Code writes next for its arguments."""
    warning, prefix = command_warning(entry, conversation), "Args from unknown skill: "
    if entry.get("parentUuid") != rejection.id or not warning or not warning.startswith(prefix):
        return None
    text = f"{rejection.text} {warning.removeprefix(prefix)}"
    return replace(rejection, text=text, result=f"{rejection.result}\n{warning}")


def blocks(content: object) -> list[dict[str, Any]]:
    return [item for item in content if isinstance(item, dict)] if isinstance(content, list) else []


def texts(content: object) -> list[str]:
    return [item["text"] for item in blocks(content) if isinstance(item.get("text"), str)]


def signed_out(entry: dict[str, Any], *, before: bool) -> bool:
    """Whether Claude Code is not signed in after this entry of its transcript: from the error
    it writes itself (`isApiErrorMessage`) asking to run /login, until a later entry of the main
    conversation, such as the record of `/login` or a reply, shows otherwise."""
    if entry.get("isSidechain") or entry.get("type") not in ("user", "assistant"):
        return before
    message = entry.get("message")
    message = message if isinstance(message, dict) else {}
    error = entry.get("isApiErrorMessage") is True or message.get("model") == "<synthetic>"
    asks = any(SIGN_IN.search(text) for text in texts(message.get("content")))
    return entry.get("type") == "assistant" and error and asks


def origin_kind(entry: dict[str, Any]) -> str | None:
    origin = entry.get("origin")
    kind = origin.get("kind") if isinstance(origin, dict) else None
    return kind if isinstance(kind, str) else None


def from_channel(entry: dict[str, Any]) -> bool:
    return entry.get("origin") == {"kind": "channel", "server": "qoqpit"}


def user_notice(entry: dict[str, Any]) -> str | None:
    if from_channel(entry):
        return None
    for origin in (entry.get("turnOrigin"), origin_kind(entry)):
        if isinstance(origin, str) and origin != "human":
            return NOTICE_BY_ORIGIN.get(origin, "Claude Code started a turn.")
    return None


def queued_prompt(attachment: object) -> tuple[list[str], str | None]:
    if (
        not isinstance(attachment, dict)
        or attachment.get("type") != "queued_command"
        or attachment.get("commandMode", "prompt") != "prompt"
    ):
        return [], None
    origin = origin_kind(attachment)
    if origin != "human" and not from_channel(attachment):
        return [], NOTICE_BY_ORIGIN.get(origin or "", "Claude Code queued an input.")
    prompt = attachment.get("prompt")
    return [prompt] if isinstance(prompt, str) else [], None


SKILL_COMMAND = re.compile(
    r"\s*<command-message>[^<]*</command-message>\s*<command-name>(/[^<\s]+)</command-name>"
    r"(?:\s*<command-args>(.*?)</command-args>)?\s*",
    re.DOTALL,
)
"""How Claude Code records a skill run as a command, such as `/crumbs:shorten short`: its
message, name and arguments in tags, the skill's own words following in a meta entry."""


def skill_command(words: list[str]) -> str:
    """The command a user entry ran as a skill, as typed, or nothing."""
    if len(words) != 1 or (match := SKILL_COMMAND.fullmatch(words[0])) is None:
        return ""
    return f"{match[1]} {(match[2] or '').strip()}".strip()


def prompt_text(words: list[str]) -> str:
    kept = []
    for word in words:
        visible = NOISE.sub("", found[1] if (found := CHANNEL.fullmatch(word.strip())) else word)
        if visible.strip() or visible == word:
            kept.append(visible)
    return person_text("\n".join(kept))


def user_content(content: object) -> tuple[list[dict[str, Any]], list[str], bool]:
    if isinstance(content, str):
        return [], [content], False
    parts = blocks(content)
    words = texts([part for part in parts if part.get("type") == "text"])
    interrupted = len(parts) == len(words) == 1 and words[0].startswith(INTERRUPTED)
    return parts, words, interrupted


def user_events(
    uuid: str,
    parts: list[dict[str, Any]],
    words: list[str],
    at: datetime,
    position: InputPosition | None,
) -> Iterator[ConversationEvent]:
    """The events of a user entry: its tool results, then the person's message, with the
    pictures sent with it."""
    yield from tool_results(uuid, parts, at)
    if text := prompt_text(words) or skill_command(words):
        yield ConversationEvent(uuid, "person", at, text, position=position, images=pictures(parts))


def reply_events(uuid: str, message: dict[str, Any], at: datetime) -> Iterator[ConversationEvent]:
    """The events of an assistant entry: its text, and its calls of tools."""
    if not isinstance(reply := message.get("id"), str):
        return
    for index, block in enumerate(blocks(message.get("content"))):
        id = f"{uuid}:{index}"
        if block.get("type") == "text" and isinstance(block.get("text"), str):
            yield ConversationEvent(id, "assistant", at, block["text"], reply=reply)
        elif block.get("type") == "tool_use":
            text = json.dumps(block.get("input", {}), ensure_ascii=False)
            tool, call = block.get("name"), block.get("id")
            yield ConversationEvent(id, "tool-call", at, text, reply, tool, call)


def tool_results(
    uuid: str, parts: list[dict[str, Any]], at: datetime
) -> Iterator[ConversationEvent]:
    for index, part in enumerate(parts):
        if part.get("type") == "tool_result":
            result = part.get("content")
            text = result if isinstance(result, str) else "\n".join(texts(result))
            call, error = part.get("tool_use_id"), part.get("is_error") is True
            images = pictures(result)
            yield ConversationEvent(
                f"{uuid}:{index}", "tool-result", at, text, call=call, error=error, images=images
            )


def pictures(content: object) -> tuple[EventImage, ...]:
    """The pictures of a message's or a tool result's image blocks, in order."""
    found = (
        event_image(source.get("media_type"), source.get("data"))
        for part in blocks(content)
        if part.get("type") == "image" and isinstance(source := part.get("source"), dict)
    )
    return tuple(image for image in found if image is not None)


def enqueued(
    entry: dict[str, Any], position: InputPosition | None, namespace: UUID
) -> ConversationEvent | None:
    """A prompt Claude Code took while it worked, as its queue records it."""
    if (entry.get("type"), entry.get("operation")) != ("queue-operation", "enqueue"):
        return None
    content = entry.get("content")
    if not isinstance(content, str) or position is None or entry.get("isSidechain"):
        return None
    text = prompt_text([content])
    if not text:
        return None
    id = str(uuid5(namespace, f"enqueue:{position.path}:{position.offset}"))
    at = moment(entry.get("timestamp"))
    return ConversationEvent(id, "input-accepted", at, text, position=position)
