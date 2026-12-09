#!/usr/bin/env python3
"""qoqpit-note: the notes this session's agent keeps for the person, beside the chat.

The kernel installs this command beside `qoqpit-message`, with the same identity, in the
folder `$QOQPIT_MESSAGES` names: it lists the notes this session holds, shows one, and
creates or writes one from standard input, as this session. A note is HTML: headings,
paragraphs, lists, tables, inline SVG; no script and nothing loaded from elsewhere. Show a
note before writing it, and name the version shown with --base: a write based on an older
version is refused, so that nobody's change is lost. It also opens a note on the person's
page of this session and frames a part of it there while the agent talks about it.
"""

import argparse
import json
import os
import re
import sys
import time
import unicodedata
import urllib.request
from pathlib import Path
from typing import Any

FOLDER_VARIABLE = "QOQPIT_MESSAGES"
IDENTITY = "identity.json"
RETRIES = (0.2, 0.5, 1.0)
"""Seconds to wait before each new attempt when the kernel does not answer."""
TIMEOUT = 10
MOVE_TIMEOUT = 30
"""Seconds to wait for a move of the person's page, which waits for the pages' answers."""
PAGE_MOVES = {
    "open": "kernel.notes.open",
    "point": "kernel.notes.point",
    "clear": "kernel.notes.clearPoint",
}
"""The kernel's method of each move of the person's page."""
UNDIVIDED = str.maketrans({"ł": "l", "Ł": "L", "ø": "o", "Ø": "O", "đ": "d", "Đ": "D", "ß": "ss"})
"""Letters that are not a plain letter with a mark, as an id spells them."""
TRIES = 20
"""Ids tried for a new note when others are taken meanwhile."""
REFUSED, USAGE, UNREACHABLE = 1, 2, 3


class CommandError(Exception):
    def __init__(
        self, message: str, code: int, *, data: dict[str, Any] | None = None, retried: bool = False
    ) -> None:
        super().__init__(message)
        self.code = code
        self.data = data or {}
        self.retried = retried


def identity() -> dict[str, Any]:
    """This session's id, key and the kernel's address, as the kernel installed them."""
    folder = os.environ.get(FOLDER_VARIABLE)
    if not folder:
        raise CommandError(f"${FOLDER_VARIABLE} is not set: run this in a Qoqpit session", USAGE)
    try:
        found: dict[str, Any] = json.loads(Path(folder, IDENTITY).read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise CommandError(f"this session's identity cannot be read: {error}", USAGE) from None
    if not found.get("api"):
        raise CommandError("the kernel's address is not known yet: try again shortly", USAGE)
    return found


def call(api: str, method: str, params: dict[str, Any], timeout: float = TIMEOUT) -> Any:
    """Call the kernel, trying again while it does not answer; a refusal is not retried."""
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
    request = urllib.request.Request(  # noqa: S310 - the address is the kernel's, as it installed it
        api, data=body, headers={"Content-Type": "application/json"}
    )
    answer: dict[str, Any] = {}
    waits = iter(RETRIES)
    retried = False
    while True:
        try:
            with urllib.request.urlopen(request, timeout=timeout) as reply:  # noqa: S310 - the same
                answer = json.load(reply)
            break
        except (OSError, ValueError) as error:
            wait = next(waits, None)
            if wait is None:
                raise CommandError(
                    f"the kernel did not answer at {api}: {error}", UNREACHABLE
                ) from None
            retried = True
            time.sleep(wait)
    if "error" in answer:
        failure = answer["error"]
        details = failure.get("data")
        data = details if isinstance(details, dict) else {}
        reason = data.get("reason") or failure.get("message")
        raise CommandError(f"refused: {reason}", REFUSED, data=data, retried=retried)
    return answer["result"]


def slug(title: str) -> str:
    """An id made from a title, as the kernel makes one."""
    plain = unicodedata.normalize("NFKD", title.translate(UNDIVIDED)).encode("ascii", "ignore")
    words = re.findall(r"[a-z0-9]+", plain.decode().lower())
    return "-".join(words)[:50].strip("-") or "note"


def content_of(arguments: argparse.Namespace) -> str:
    if arguments.file is not None:
        return Path(arguments.file).read_text(encoding="utf-8")
    return sys.stdin.read()


def create(api: str, key: str, title: str, content: str) -> Any:
    """Create the note under an id made from its title and free when tried. Trying again
    with the same id, title and content creates it once, whatever answer was lost."""
    base = slug(title)
    for number in range(1, TRIES + 1):
        taken = {note["id"] for note in call(api, "kernel.notes.list", {})["notes"]}
        id = base if number == 1 else f"{base}-{number}"
        if id in taken:
            continue
        params = {"key": key, "title": title, "content": content, "id": id}
        try:
            return call(api, "kernel.notes.create", params)
        except CommandError as error:
            if error.data.get("taken") not in {"note", "deleted"}:
                raise
    raise CommandError(f"no free id for a note named {title!r}: give another title", REFUSED)


def write(api: str, me: dict[str, Any], arguments: argparse.Namespace) -> Any:
    """Write the note; a refusal after an answer was lost is checked against the note, which
    the lost write may have made already."""
    content = content_of(arguments)
    params = {"key": me["key"], "id": arguments.id, "content": content, "base": arguments.base}
    if arguments.title is not None:
        params["title"] = arguments.title
    try:
        return call(api, "kernel.notes.write", params)
    except CommandError as error:
        expected = arguments.base + 1
        if not error.retried or error.data.get("version") != str(expected):
            raise
        try:
            note = call(api, "kernel.notes.get", {"id": arguments.id})
        except CommandError:
            raise error from None
        ours = (note["version"], note["writer"], note["content"])
        if ours != (expected, me["session"], content):
            raise
        if arguments.title is not None and note["title"] != arguments.title:
            raise
        return note


def page_move(api: str, key: str, arguments: argparse.Namespace) -> Any:
    """Open a note on the person's page of this session, frame a part of it, or take the
    frame away; refused, and nothing moved, when no page took it."""
    params = {"key": key}
    for name in ("note", "part"):
        if getattr(arguments, name, None) is not None:
            params[name] = getattr(arguments, name)
    return call(api, PAGE_MOVES[arguments.command], params, MOVE_TIMEOUT)


def run(arguments: argparse.Namespace) -> Any:
    me = identity()
    api, session = me["api"], me["session"]
    match arguments.command:
        case "list":
            return call(api, "kernel.notes.list", {"session": session})["notes"]
        case "show":
            return call(api, "kernel.notes.get", {"id": arguments.id, "version": arguments.version})
        case "versions":
            return call(api, "kernel.notes.versions", {"id": arguments.id})["versions"]
        case "create":
            return create(api, me["key"], arguments.title, content_of(arguments))
        case "open" | "point" | "clear":
            return page_move(api, me["key"], arguments)
        case _:
            return write(api, me, arguments)


def parser() -> argparse.ArgumentParser:
    commands = argparse.ArgumentParser(prog="qoqpit-note", description=__doc__.split("\n")[0])
    chosen = commands.add_subparsers(dest="command", required=True)
    chosen.add_parser("list", help="the notes this session holds, without their content")
    show = chosen.add_parser("show", help="a note with its content and its version")
    show.add_argument("id")
    show.add_argument("--version", type=int, help="an earlier version, while it is kept")
    versions = chosen.add_parser("versions", help="the kept versions of a note")
    versions.add_argument("id")
    create = chosen.add_parser("create", help="create a note from standard input or --file")
    create.add_argument("title")
    create.add_argument("--file", help="read the content from this file")
    write = chosen.add_parser("write", help="write a note from standard input or --file")
    write.add_argument("id")
    write.add_argument("--base", type=int, required=True, help="the version shown last")
    write.add_argument("--title", help="a new title")
    write.add_argument("--file", help="read the content from this file")
    opened = chosen.add_parser(
        "open",
        help="open a note this session holds beside the chat on the person's page of this "
        "session, or once that page is next opened when none is open now",
    )
    opened.add_argument("note", help="the note's title or id")
    point = chosen.add_parser(
        "point", help="frame a part of the note open on that page while you talk about it"
    )
    point.add_argument("part", help="#id of an element, a heading, or a short quote of the part")
    point.add_argument("--note", help="the note the page must show, by its title or id")
    chosen.add_parser("clear", help="take the frame of the last point away")
    return commands


def main(argv: list[str] | None = None) -> int:
    arguments = parser().parse_args(argv)
    try:
        result = run(arguments)
    except CommandError as error:
        sys.stderr.write(f"qoqpit-note: {error}\n")
        return error.code
    except OSError as error:
        sys.stderr.write(f"qoqpit-note: {error}\n")
        return USAGE
    sys.stdout.write(json.dumps(result, indent=2, ensure_ascii=False) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
