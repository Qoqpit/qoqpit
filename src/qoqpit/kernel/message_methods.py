"""The public API of messages between agents, `kernel.messages.*` and their event, and of
the wakes agents set for their own sessions, `kernel.wakes.*`."""

from qoqpit.kernel.api.table import Namespace
from qoqpit.kernel.message_records import (
    Message,
    MessageList,
    MessageQuery,
    MessageRead,
    MessageReply,
    MessageSend,
    PeerList,
    PeerQuery,
)
from qoqpit.kernel.messages import Messages
from qoqpit.kernel.session_records import refused
from qoqpit.kernel.session_sleep import Sleeps
from qoqpit.kernel.wake_records import WakeOwner, WakeSet, WakeShown
from qoqpit.kernel.wakes import Wakes

SIDE_CHAT = "a side chat sends no messages; the person sends its summary back to its session"


async def not_side_chat(messages: Messages, key: str) -> None:
    """Refuse the agent of a side chat, which is no session of the agents' messaging."""
    if (await messages.sender(key)).side is not None:
        raise refused(SIDE_CHAT)


def declare(kernel: Namespace, messages: Messages, wakes: Wakes, sleeps: Sleeps) -> None:
    kernel.topic(
        "messages.changed",
        Message,
        "A message between agents was sent, or it was offered, delivered, read or refused.",
    )

    @kernel.method("messages.send", finish_on_disconnect=True)
    async def send(params: MessageSend) -> Message:
        """Send a message from the agent of the session the key names to another session's.

        It is kept at once and delivered into the recipient's conversation, with a
        header naming the sender, once the recipient's agent can take it. A recipient that
        fell asleep by itself is woken for it; one the person put to sleep holds it until it
        is woken, which `held` tells the sender. Refused for a key the kernel did not give,
        for a recipient that is unknown or ended, and for a side chat's agent.
        """
        await not_side_chat(messages, params.key)
        return sleeps.told(await messages.send(params.key, params.to, params.text, params.id))

    @kernel.method("messages.reply", finish_on_disconnect=True)
    async def reply(params: MessageReply) -> Message:
        """Reply to a message, as its recipient: to its sender, linked to it.

        The message is marked read; a sleeping sender is woken for the reply, or holds it,
        as for `kernel.messages.send`.
        """
        await not_side_chat(messages, params.key)
        return sleeps.told(await messages.reply(params.key, params.to, params.text, params.id))

    @kernel.method("messages.read", finish_on_disconnect=True)
    async def read(params: MessageRead) -> Message:
        """Mark a message read, as its recipient; nothing is sent back."""
        return await messages.read(params.key, params.id)

    @kernel.method("messages.list")
    async def list_messages(params: MessageQuery) -> MessageList:
        """A session's messages, sent and received, the newest last."""
        found = messages.of(params.session, inbox=params.inbox, search=params.search)
        return MessageList(messages=found[-params.limit :])

    @kernel.method("messages.peers")
    async def peers(params: PeerQuery) -> PeerList:
        """The sessions a message can be sent to: every one not ended, side chats left out."""
        return PeerList(peers=messages.peers(params.session))

    @kernel.method("wakes.set", finish_on_disconnect=True)
    async def set_wake(params: WakeSet) -> WakeShown:
        """Wake the agent of the session the key names at these minutes of each hour.

        At each of them, while the conversation it is set in is idle, the text is given to
        the agent once as the kernel's words; a minute through which the agent works or does
        not run is skipped, and one given that the agent has yet to take holds the next.
        Replaces the session's earlier wake; a new conversation in the session has none.
        Refused for a key the kernel did not give and while the conversation is not known.
        """
        return await wakes.set(params)

    @kernel.method("wakes.get")
    async def get_wake(params: WakeOwner) -> WakeShown:
        """The wake of the session the key names, or of the session named by its id."""
        return await wakes.get(params)

    @kernel.method("wakes.off", finish_on_disconnect=True)
    async def turn_off_wake(params: WakeOwner) -> WakeShown:
        """Turn off the wake of the session the key names, as its agent, or of the session
        named by its id, as the person."""
        return await wakes.off(params)
