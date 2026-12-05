"""The public API of conversations: reading, sending and stopping, and their event."""

from qoqpit.kernel.api.table import Namespace
from qoqpit.kernel.chat_records import (
    ChatChanged,
    ChatPage,
    ChatRead,
    NewMessage,
    Sent,
)
from qoqpit.kernel.chats import Outgoing
from qoqpit.kernel.session_methods import SessionId
from qoqpit.kernel.session_records import SessionInfo
from qoqpit.kernel.sessions import Sessions


def declare(kernel: Namespace, sessions: Sessions) -> None:
    kernel.topic(
        "sessions.chat.changed",
        ChatChanged,
        "A session's conversation gained an event, or an event of it changed.",
    )

    @kernel.method("sessions.chat")
    async def chat(params: ChatRead) -> ChatPage:
        """The latest events of a session's conversation, or those before an event.

        With the messages the agent has yet to take. Read until the session is removed,
        whether or not its agent runs.
        """
        sessions.record(params.id)
        return await sessions.chats.page(params.id, params.limit, params.before)

    @kernel.method("sessions.send")
    async def send(params: NewMessage) -> Sent:
        """Give a session's agent a message from the person.

        It is shown at once, waiting until the agent takes it. Another session's agent
        sends through `kernel.messages.send`. An instruction, such as to answer briefly,
        follows the message for the agent only; the conversation shows the message without
        it.
        """
        return await sessions.send(params.id, Outgoing(params.text, params.instruction))

    @kernel.method("sessions.stop")
    async def stop(params: SessionId) -> SessionInfo:
        """Stop the current turn of a session's agent; nothing when it is not working."""
        return await sessions.stop(params.id)
