#!/usr/bin/env python3
"""qoqpit-page: move the person's page of this session when the person asks for it in words.

The kernel installs this command beside `qoqpit-message`, with the same identity, in the
folder `$QOQPIT_MESSAGES` names. It shows a session, a view, a note or a Settings page on
the pages that belong to this session, those that show it and those it moved last, opens a
plain terminal beside this session, sets the theme, the text size, the voice or its speed,
and renames this session; it changes no other session. Run alone, it lists the operations
and the values they take. A move that no page took fails with why, and nothing is reported
as done that was not.
"""

import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

FOLDER_VARIABLE = "QOQPIT_MESSAGES"
IDENTITY = "identity.json"
OPERATIONS = (
    "session",
    "view",
    "note",
    "settings",
    "theme",
    "text-size",
    "voice",
    "speed",
    "terminal",
    "rename",
)
"""The operations, as the kernel takes them (`kernel.pages.command`)."""
RETRIES = (0.2, 0.5, 1.0)
"""Seconds to wait before each new attempt while the kernel cannot be reached."""
TIMEOUT = 30
"""Seconds to wait for the kernel, which waits for the pages to say whether they took a move."""
REFUSED, USAGE, UNREACHABLE = 1, 2, 3


class CommandError(Exception):
    def __init__(self, message: str, code: int) -> None:
        super().__init__(message)
        self.code = code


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


def unreached(error: OSError) -> bool:
    """Whether the request never reached the kernel, so that trying again moves nothing twice."""
    reason = error.reason if isinstance(error, urllib.error.URLError) else error
    return isinstance(reason, ConnectionRefusedError)


def call(api: str, method: str, params: dict[str, Any]) -> Any:
    """Call the kernel, trying again only while it cannot be reached: a move it may have made
    is not made again, and a refusal is said as it is."""
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
    request = urllib.request.Request(  # noqa: S310 - the address is the kernel's, as it installed it
        api, data=body, headers={"Content-Type": "application/json"}
    )
    waits = iter(RETRIES)
    while True:
        try:
            with urllib.request.urlopen(request, timeout=TIMEOUT) as reply:  # noqa: S310 - the same
                answer: dict[str, Any] = json.load(reply)
            break
        except (OSError, ValueError) as error:
            wait = next(waits, None) if isinstance(error, OSError) and unreached(error) else None
            if wait is None:
                raise CommandError(
                    f"the kernel did not answer at {api}: {error}; the move may or may not "
                    "have been made",
                    UNREACHABLE,
                ) from None
            time.sleep(wait)
    if "error" in answer:
        failure = answer["error"]
        data = failure.get("data")
        reason = data.get("reason") if isinstance(data, dict) else None
        raise CommandError(str(reason or failure.get("message")), REFUSED)
    return answer["result"]


def listing(operations: list[dict[str, Any]]) -> str:
    """Each operation's usage and what it does, with the values it takes now."""
    lines = []
    for operation in operations:
        lines += [operation["usage"], f"    {operation['about']}"]
        if operation["values"]:
            lines.append(f"    Values: {', '.join(operation['values'])}")
    return "\n".join(lines)


def params(arguments: list[str]) -> dict[str, Any]:
    """What the kernel is asked: the operation and its value, and for `view` the session
    named after the view."""
    op, rest = arguments[0], arguments[1:]
    if op not in OPERATIONS:
        raise CommandError(
            f"there is no operation {op!r}: run qoqpit-page alone to list them", USAGE
        )
    if op == "terminal" and rest:
        raise CommandError("terminal takes nothing after it", USAGE)
    asked: dict[str, Any] = {"op": op}
    if op == "view" and len(rest) > 1:
        asked["session"] = " ".join(rest[1:])
        rest = rest[:1]
    if rest:
        asked["value"] = " ".join(rest)
    return asked


def run(arguments: list[str]) -> str:
    me = identity()
    if not arguments or arguments[0] in ("-h", "--help"):
        found = call(me["api"], "kernel.pages.commands", {"key": me["key"]})
        return listing(found["operations"])
    asked = {"key": me["key"], **params(arguments)}
    done = call(me["api"], "kernel.pages.command", asked)
    return str(done["said"])


def main(argv: list[str] | None = None) -> int:
    try:
        said = run(sys.argv[1:] if argv is None else argv)
    except CommandError as error:
        sys.stderr.write(f"{error}\n")
        return error.code
    sys.stdout.write(said + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
