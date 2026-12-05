"""Calls and checks the conversation tests make."""

from typing import Any

import anyio

from qoqpit.kernel.api.events import Connection
from qoqpit.kernel.chat_records import Sender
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


async def send(
    kernel: Kernel,
    id: str,
    text: str,
    from_session: str | None = None,
    instruction: str | None = None,
) -> dict[str, Any]:
    """Send as the person through the API, with an instruction for the agent when given,
    or, with `from_session`, as another session's agent the way the kernel gives its
    messages."""
    if from_session is None:
        params = {"id": id, "text": text}
        if instruction is not None:
            params["instruction"] = instruction
        sent: dict[str, Any] = await kernel.call("kernel.sessions.send", params)
    else:
        sender = Sender(kind="session", session=from_session)
        sent = (await kernel.sessions.send(id, text, sender)).model_dump(mode="json")
    await anyio.wait_all_tasks_blocked()
    return sent
