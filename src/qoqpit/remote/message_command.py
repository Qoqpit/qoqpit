#!/usr/bin/env python3
"""qoqpit-message: messages to other agents' sessions, sent as this session's agent.

The kernel installs this command for each session it starts, in any place, beside the
session's identity, in the folder `$QOQPIT_MESSAGES` names. The command acts as that
session only: the kernel takes the sender from the session's key, and the command has no
way to name another. In the local place it calls the kernel at its address; elsewhere, and
when the kernel cannot be reached there, it leaves its request in the session's outbox,
which the kernel reads through its own connection to the place, and reads the answer the
kernel writes back; `qoqpit-page`, installed beside it, leaves its requests in the same
outbox. A send, a reply or a read the kernel does not answer is kept there and
given to the kernel once it can be, with the same id, and the command says it is kept. A
send is retried with the same id when the kernel's answer is lost, and the kernel keeps
one message per id. `wake` sets this session's own wake: the kernel gives the agent the
text at those minutes of each hour while its conversation is idle.
"""

import argparse
import fcntl
import json
import os
import socket
import sys
import time
import urllib.error
import urllib.request
import uuid
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import Any

FOLDER_VARIABLE = "QOQPIT_MESSAGES"
IDENTITY = "identity.json"
OUTBOX, DONE, LOCK = "outbox.jsonl", "done.json", "outbox.lock"
RETRIES = (0.2, 0.5, 1.0)
"""Seconds to wait before each new attempt when the kernel does not answer."""
TIMEOUT = 10
WAIT = 10.0
"""Seconds to wait for the kernel's answer to a request left in the outbox."""
POLL = 0.1
REFUSED, USAGE, UNREACHABLE = 1, 2, 3
MINUTES = range(60)
"""The minutes of an hour a wake can name."""
KEPT = frozenset(
    {
        "kernel.messages.send",
        "kernel.messages.reply",
        "kernel.messages.read",
        "kernel.wakes.set",
        "kernel.wakes.off",
    }
)
"""The requests kept in the outbox while the kernel cannot be reached."""
SENT = frozenset({"kernel.messages.send", "kernel.messages.reply"})


class CommandError(Exception):
    def __init__(self, message: str, code: int) -> None:
        super().__init__(message)
        self.code = code


def identity() -> dict[str, Any]:
    """This session's id and key, and how it reaches the kernel, as the kernel installed them."""
    folder = os.environ.get(FOLDER_VARIABLE)
    if not folder:
        raise CommandError(f"${FOLDER_VARIABLE} is not set: run this in a Qoqpit session", USAGE)
    try:
        found: dict[str, Any] = json.loads(Path(folder, IDENTITY).read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise CommandError(f"this session's identity cannot be read: {error}", USAGE) from None
    if not found.get("api") and not (found.get("outbox") and found.get("answers")):
        raise CommandError("the kernel's address is not known yet: try again shortly", USAGE)
    return found


def outcome(answer: dict[str, Any]) -> Any:
    """The result of the kernel's answer; its refusal, with the reason, raised."""
    if "error" in answer:
        failure = answer["error"]
        data = failure.get("data")
        reason = data.get("reason") if isinstance(data, dict) else None
        raise CommandError(f"refused: {reason or failure.get('message')}", REFUSED)
    return answer["result"]


def posted(api: str, method: str, params: dict[str, Any]) -> Any:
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
    return outcome(answer)


def kept(method: str, params: dict[str, Any]) -> dict[str, Any]:
    """What the command says of a request kept in the outbox."""
    found = {"id": params["id"]} if params.get("id") else {}
    what = f"Message kept on {socket.gethostname()} for delivery"
    if method in SENT:
        what += f" (id {params['id']})"
    else:
        what = what.replace("Message", "Request", 1)
    note = f"Connection unavailable. {what}. It is sent once when the connection is back."
    return found | {"state": "kept", "note": note}


class Kernel:
    """The kernel as this session reaches it: at its address, or through the outbox."""

    def __init__(self, found: dict[str, Any]) -> None:
        self.session: str = found["session"]
        self.key: str = found["key"]
        self.api: str | None = found.get("api") or None
        self.outbox = Path(found.get("outbox") or "")
        self.answers = Path(found.get("answers") or "")
        self.keeps = bool(found.get("outbox") and found.get("answers"))
        """Whether the kernel gave the session an outbox."""
        self.away = False
        """Whether a request left in the outbox went unanswered, so others are not waited for."""

    def call(self, method: str, params: dict[str, Any]) -> Any:
        if self.api is None:
            return self.relayed(method, params)
        try:
            return posted(self.api, method, params)
        except CommandError as error:
            if error.code != UNREACHABLE or method not in KEPT or not self.keeps:
                raise
            try:
                self.leave(method, params)
            except OSError:
                raise error from None
            return kept(method, params)

    def relayed(self, method: str, params: dict[str, Any]) -> Any:
        """Leave the request in the outbox and wait for the answer; a request the kernel
        does not answer is kept when it changes something, and taken back otherwise."""
        id = self.leave(method, params)
        if not self.away:
            answer = self.awaited(id)
            if answer is not None:
                return outcome(answer)
            self.away = True
        if method in KEPT:
            return kept(method, params)
        with self.locked():
            self.compact({id})
        raise CommandError(
            f"the kernel did not answer through this machine's connection in {WAIT:.0f}s: "
            "try again later",
            UNREACHABLE,
        )

    @contextmanager
    def locked(self) -> Iterator[Path]:
        """The outbox, for this command alone while it changes it."""
        handle = os.open(self.outbox / LOCK, os.O_CREAT | os.O_RDWR, 0o600)
        try:
            fcntl.flock(handle, fcntl.LOCK_EX)
            yield self.outbox / OUTBOX
        finally:
            os.close(handle)

    def leave(self, method: str, params: dict[str, Any]) -> str:
        """Append the request to the outbox, after dropping those the kernel did."""
        id = str(uuid.uuid4())
        request = {"id": id, "method": method, "params": params, "key": self.key}
        line = (json.dumps(request, ensure_ascii=False) + "\n").encode()
        with self.locked() as outbox:
            self.compact(self.done())
            handle = os.open(outbox, os.O_CREAT | os.O_WRONLY | os.O_APPEND, 0o600)
            try:
                os.write(handle, line)
                os.fsync(handle)
            finally:
                os.close(handle)
        return id

    def done(self) -> set[str]:
        """The requests the kernel says it did."""
        try:
            named = json.loads((self.answers / DONE).read_text(encoding="utf-8"))["done"]
        except (OSError, ValueError, KeyError, TypeError):
            return set()
        return {id for id in named if isinstance(id, str)}

    def compact(self, done: set[str]) -> None:
        """Drop the requests `done` from the outbox, while it is locked."""
        path = self.outbox / OUTBOX
        try:
            lines = path.read_bytes().splitlines(keepends=True)
        except FileNotFoundError:
            return
        left = [line for line in lines if request_id(line) not in done]
        if len(left) == len(lines):
            return
        staged = path.with_name(f".{OUTBOX}.{uuid.uuid4().hex}")
        handle = os.open(staged, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        try:
            os.write(handle, b"".join(left))
            os.fsync(handle)
        finally:
            os.close(handle)
        staged.replace(path)

    def awaited(self, id: str, wait: float | None = None) -> dict[str, Any] | None:
        """The kernel's answer to the request, once written, or None after `wait` seconds,
        `WAIT` unless given."""
        limit = WAIT if wait is None else wait
        path, deadline = self.answers / f"{id}.json", time.monotonic() + limit
        while True:
            with suppress(OSError, ValueError):
                found: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
                return found
            if time.monotonic() >= deadline:
                return None
            time.sleep(POLL)


def request_id(line: bytes) -> str | None:
    try:
        found = json.loads(line)
    except ValueError:
        return None
    id = found.get("id") if isinstance(found, dict) else None
    return id if isinstance(id, str) else None


def recipient(kernel: Kernel, name: str) -> str:
    """The session to send to: a peer's id, or the name of exactly one peer; while the
    kernel cannot be reached, as given."""
    try:
        peers = kernel.call("kernel.messages.peers", {"session": kernel.session})["peers"]
    except CommandError as error:
        if error.code != UNREACHABLE:
            raise
        return name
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


def sent(kernel: Kernel, method: str, params: dict[str, Any]) -> Any:
    """Send once, whatever the retries: a lost answer is told with the id to send again."""
    try:
        return kernel.call(method, params)
    except CommandError as error:
        if error.code != UNREACHABLE:
            raise
        again = f"the message {params['id']} may have been sent; run the command again with --id"
        raise CommandError(
            f"{error} ({again} {params['id']} to send it once)", UNREACHABLE
        ) from None


def wake(kernel: Kernel, arguments: argparse.Namespace) -> Any:
    """Show this session's wake, turn it off, or set it to the minutes and text given."""
    key = kernel.key
    if arguments.minutes is None:
        return kernel.call("kernel.wakes.get", {"key": key})
    if arguments.minutes == "off":
        return kernel.call("kernel.wakes.off", {"key": key})
    try:
        minutes = [int(minute) for minute in arguments.minutes.split(",")]
    except ValueError:
        minutes = []
    if not minutes or not all(minute in MINUTES for minute in minutes):
        raise CommandError("give minutes of the hour from 0 to 59, such as 0,30, or off", USAGE)
    params = {"key": key, "minutes": minutes, "text": text_of(arguments)}
    return kernel.call("kernel.wakes.set", params)


def run(arguments: argparse.Namespace) -> Any:
    kernel = Kernel(identity())
    if arguments.command == "wake":
        return wake(kernel, arguments)
    return exchange(kernel, arguments)


def exchange(kernel: Kernel, arguments: argparse.Namespace) -> Any:
    """Do what the command says with messages."""
    session, key = kernel.session, kernel.key
    match arguments.command:
        case "peers":
            return kernel.call("kernel.messages.peers", {"session": session})["peers"]
        case "send":
            to = recipient(kernel, arguments.to)
            params = {"key": key, "to": to, "text": text_of(arguments), "id": arguments.id}
            return sent(kernel, "kernel.messages.send", params)
        case "reply":
            params = {
                "key": key,
                "to": arguments.to,
                "text": text_of(arguments),
                "id": arguments.id,
            }
            return sent(kernel, "kernel.messages.reply", params)
        case "read":
            return kernel.call("kernel.messages.read", {"key": key, "id": arguments.id})
        case "inbox":
            query = {"session": session, "inbox": True}
            return kernel.call("kernel.messages.list", query)["messages"]
        case _:
            query = {"session": session, "search": arguments.search}
            return kernel.call("kernel.messages.list", query)["messages"]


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
