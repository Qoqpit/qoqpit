"""The public API of conversations: reading, sending and stopping, their event, and
answering the questions an agent asks in them (`question_methods`)."""

from qoqpit.kernel import answer_lengths
from qoqpit.kernel.api.events import EventHub
from qoqpit.kernel.api.table import Namespace
from qoqpit.kernel.attachments import declare as declare_attachments
from qoqpit.kernel.attachments import given_files
from qoqpit.kernel.chat_pictures import ChatImageRead, ChatPicture, picture
from qoqpit.kernel.chat_records import (
    ChatChanged,
    ChatPage,
    ChatRead,
    NewMessage,
    RemoveWaiting,
    Sent,
    WaitingRemoved,
)
from qoqpit.kernel.chats import Outgoing
from qoqpit.kernel.question_methods import declare as declare_answers
from qoqpit.kernel.session_methods import SessionId
from qoqpit.kernel.session_records import SessionInfo
from qoqpit.kernel.session_sleep import Sleeps
from qoqpit.kernel.sessions import Sessions
from qoqpit.kernel.settings import Settings


def declare(
    kernel: Namespace, sessions: Sessions, sleeps: Sleeps, events: EventHub, settings: Settings
) -> None:
    declare_attachments(kernel, sessions)
    declare_answers(kernel, sessions, events, settings)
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

    @kernel.method("sessions.chat.image")
    async def chat_image(params: ChatImageRead) -> ChatPicture:
        """A picture of a session's conversation: one an event holds (`images`), by the event
        and its place among them, or an image file a message or a tool's input names, by its
        path, read on the session's place by the rule `kernel.sessions.files.read` reads by.
        A file outside the session's folder, one the conversation does not name and one that
        is not an image are refused with the reason; one too large comes without its data."""
        return await picture(sessions, params)

    @kernel.method("sessions.send", finish_on_disconnect=True)
    async def send(params: NewMessage) -> Sent:
        """Give a session's agent a message from the person.

        It is shown at once, waiting until the agent takes it. A sleeping session is woken
        first. The files it names (`kernel.sessions.attach`) reach the agent before the words,
        each as its path and a space, as one message; the conversation shows them apart.
        Another session's agent sends through `kernel.messages.send`. An instruction, such as
        to answer briefly, or the note of the answer length asked for follows the message for
        the agent only; the conversation shows the message without it.
        """
        text = params.text if params.text.strip() else ""
        files = await given_files(sessions, params.id, text, params.files)
        await sleeps.woken(params.id)
        note = answer_lengths.instruction(text, params.answer_length)
        instruction = params.instruction if note is None else note
        outgoing = Outgoing(text, instruction, operation_key=params.operation_key, files=files)
        return await sessions.send(params.id, outgoing)

    @kernel.method("sessions.removeWaiting", finish_on_disconnect=True)
    async def remove_waiting(params: RemoveWaiting) -> WaitingRemoved:
        """Remove one of the person's waiting messages or report that the agent took it.

        When receipt is uncertain, this stops waiting for it. Check the terminal draft
        before removing it. An Enter that reached the agent may still produce a turn.
        """
        sessions.record(params.id)
        return await sessions.chats.remove_waiting(params.id, params.event)

    @kernel.method("sessions.stop", finish_on_disconnect=True)
    async def stop(params: SessionId) -> SessionInfo:
        """Stop the current turn of a session's agent; nothing when it is not working."""
        return await sessions.stop(params.id)
