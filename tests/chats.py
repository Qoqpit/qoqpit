"""Calls and checks the conversation tests make."""

from typing import Any

import anyio

from qoqpit.kernel.api.events import Connection
from qoqpit.kernel.chats import CHAT_CHANGED
from qoqpit.kernel.core import Kernel
from qoqpit.kernel.harnesses import Usage
from tests.sessions import received


def usage(reply: str) -> Usage:
    return Usage(reply, "fake-small", fresh_input=10, output=3)


async def chat(kernel: Kernel, id: str, **params: Any) -> dict[str, Any]:
    page: dict[str, Any] = await kernel.call("kernel.sessions.chat", {"id": id, **params})
    return page


def texts(events: list[dict[str, Any]]) -> list[str]:
    return [event["text"] for event in events]


def subscribed(kernel: Kernel) -> Connection:
    connection = Connection()
    kernel.events.subscribe(connection, [CHAT_CHANGED], None)
    return connection


def changes(connection: Connection) -> list[dict[str, Any]]:
    return [event["payload"] for event in received(connection)]


async def send(kernel: Kernel, id: str, text: str, **params: str) -> dict[str, Any]:
    sent: dict[str, Any] = await kernel.call(
        "kernel.sessions.send", {"id": id, "text": text, **params}
    )
    await anyio.wait_all_tasks_blocked()
    return sent
