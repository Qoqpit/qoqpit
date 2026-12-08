#!/usr/bin/env python3
"""qoqpit-message: messages to other agents' sessions, sent as this session's agent.

The kernel installs this command for each session it starts, beside the session's
identity, in the folder `$QOQPIT_MESSAGES` names. The command acts as that session only:
the kernel takes the sender from the session's key, and the command has no way to name
another. A send is retried with the same id when the kernel's answer is lost, and the
kernel keeps one message per id. `wake` sets this session's own wake: the kernel gives the
agent the text at those minutes of each hour while its conversation is idle.
"""

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import Any

FOLDER_VARIABLE = "QOQPIT_MESSAGES"
IDENTITY = "identity.json"
RETRIES = (0.2, 0.5, 1.0)
"""Seconds to wait before each new attempt when the kernel does not answer."""
TIMEOUT = 10
REFUSED, USAGE, UNREACHABLE = 1, 2, 3
MINUTES = range(60)
"""The minutes of an hour a wake can name."""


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


def call(api: str, method: str, params: dict[str, Any]) -> Any:
    """Call the kernel, trying again while it does not answer; a refusal is not retried."""
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
    request = urllib.request.Request(  # noqa: S310 - the address is the kernel's, as it installed it
        api, data=body, headers={"Content-Type": "application/json"}
    )
    answer: dict[str, Any] = {}
    waits = iter(RETRIES)
    while True:
        try:
            with urllib.request.urlopen(request, timeout=TIMEOUT) as reply:  # noqa: S310 - the same
                answer = json.load(reply)
            break
        except (OSError, ValueError) as error:
            wait = next(waits, None)
            if wait is None:
                raise CommandError(
                    f"the kernel did not answer at {api}: {error}", UNREACHABLE
                ) from None
            time.sleep(wait)
    if "error" in answer:
        failure = answer["error"]
        data = failure.get("data")
        reason = data.get("reason") if isinstance(data, dict) else None
        raise CommandError(f"refused: {reason or failure.get('message')}", REFUSED)
    return answer["result"]


def recipient(api: str, me: str, name: str) -> str:
    """The session to send to: a peer's id, or the name of exactly one peer."""
    peers = call(api, "kernel.messages.peers", {"session": me})["peers"]
    if any(peer["id"] == name for peer in peers):
        return name
    named = [peer["id"] for peer in peers if peer["name"] == name]
    if len(named) > 1:
        raise CommandError(f"{len(named)} sessions are named {name!r}: give its id", USAGE)
    return named[0] if named else name


def text_of(arguments: argparse.Namespace) -> str:
    if arguments.file is not None:
        return Path(arguments.file).read_text(encoding="utf-8")
    words: list[str] = arguments.text
    if words == ["-"]:
        return sys.stdin.read()
    if not words:
        raise CommandError("give the text, - to read it from standard input, or --file", USAGE)
    return " ".join(words)


def sent(api: str, method: str, params: dict[str, Any]) -> Any:
    """Send once, whatever the retries: a lost answer is told with the id to send again."""
    try:
        return call(api, method, params)
    except CommandError as error:
        if error.code != UNREACHABLE:
            raise
        again = f"the message {params['id']} may have been sent; run the command again with --id"
        raise CommandError(
            f"{error} ({again} {params['id']} to send it once)", UNREACHABLE
        ) from None


def wake(api: str, key: str, arguments: argparse.Namespace) -> Any:
    """Show this session's wake, turn it off, or set it to the minutes and text given."""
    if arguments.minutes is None:
        return call(api, "kernel.wakes.get", {"key": key})
    if arguments.minutes == "off":
        return call(api, "kernel.wakes.off", {"key": key})
    try:
        minutes = [int(minute) for minute in arguments.minutes.split(",")]
    except ValueError:
        minutes = []
    if not minutes or not all(minute in MINUTES for minute in minutes):
        raise CommandError("give minutes of the hour from 0 to 59, such as 0,30, or off", USAGE)
    params = {"key": key, "minutes": minutes, "text": text_of(arguments)}
    return call(api, "kernel.wakes.set", params)


def run(arguments: argparse.Namespace) -> Any:
    me = identity()
    api, session, key = me["api"], me["session"], me["key"]
    if arguments.command == "wake":
        return wake(api, key, arguments)
    return exchange(api, session, key, arguments)


def exchange(api: str, session: str, key: str, arguments: argparse.Namespace) -> Any:
    """Do what the command says with messages."""
    match arguments.command:
        case "peers":
            return call(api, "kernel.messages.peers", {"session": session})["peers"]
        case "send":
            to = recipient(api, session, arguments.to)
            params = {"key": key, "to": to, "text": text_of(arguments), "id": arguments.id}
            return sent(api, "kernel.messages.send", params)
        case "reply":
            params = {
                "key": key,
                "to": arguments.to,
                "text": text_of(arguments),
                "id": arguments.id,
            }
            return sent(api, "kernel.messages.reply", params)
        case "read":
            return call(api, "kernel.messages.read", {"key": key, "id": arguments.id})
        case "inbox":
            query = {"session": session, "inbox": True}
            return call(api, "kernel.messages.list", query)["messages"]
        case _:
            query = {"session": session, "search": arguments.search}
            return call(api, "kernel.messages.list", query)["messages"]


def parser() -> argparse.ArgumentParser:
    commands = argparse.ArgumentParser(prog="qoqpit-message", description=__doc__.split("\n")[0])
    chosen = commands.add_subparsers(dest="command", required=True)
    chosen.add_parser("peers", help="the sessions a message can be sent to")
    for name, to, about in (
        ("send", "the session's id or name", "send a message to another session's agent"),
        ("reply", "the id of the message to reply to", "reply to a message you received"),
    ):
        command = chosen.add_parser(name, help=about)
        command.add_argument("to", help=to)
        command.add_argument("text", nargs="*", help="the text, or - for standard input")
        command.add_argument("--file", help="read the text from this file")
        command.add_argument(
            "--id", default=str(uuid.uuid4()), help="the message's id, to send it again once"
        )
    read = chosen.add_parser("read", help="mark a message you received read; sends nothing")
    read.add_argument("id")
    chosen.add_parser("inbox", help="the messages you were given and have not marked read")
    history = chosen.add_parser("history", help="your messages, sent and received")
    history.add_argument("search", nargs="?", help="only those whose text holds this")
    wakes = chosen.add_parser(
        "wake",
        help="be given a text at minutes of each hour while idle; off ends it, alone it shows it",
    )
    wakes.add_argument("minutes", nargs="?", help="minutes of the hour, such as 0,30; or off")
    wakes.add_argument("text", nargs="*", help="the text, or - for standard input")
    wakes.add_argument("--file", help="read the text from this file")
    return commands


def main(argv: list[str] | None = None) -> int:
    arguments = parser().parse_args(argv)
    try:
        result = run(arguments)
    except CommandError as error:
        sys.stderr.write(f"qoqpit-message: {error}\n")
        return error.code
    except OSError as error:
        sys.stderr.write(f"qoqpit-message: {error}\n")
        return USAGE
    sys.stdout.write(json.dumps(result, indent=2, ensure_ascii=False) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
