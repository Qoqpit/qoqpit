"""The public API of messages between agents: `kernel.messages.*` and their event."""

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


def declare(kernel: Namespace, messages: Messages) -> None:
    kernel.topic(
        "messages.changed",
        Message,
        "A message between agents was sent, or it was offered, delivered, read or refused.",
    )

    @kernel.method("messages.send", finish_on_disconnect=True)
    async def send(params: MessageSend) -> Message:
        """Send a message from the agent of the session the key names to another session's.

        It is kept at once and delivered into the recipient's conversation, with a
        header naming the sender, once the recipient's agent can take it. Refused for a
        key the kernel did not give, and for a recipient that is unknown or ended.
        """
        return await messages.send(params.key, params.to, params.text, params.id)

    @kernel.method("messages.reply", finish_on_disconnect=True)
    async def reply(params: MessageReply) -> Message:
        """Reply to a message, as its recipient: to its sender, linked to it.

        The message is marked read.
        """
        return await messages.reply(params.key, params.to, params.text, params.id)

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
        """The sessions a message can be sent to: every one not ended."""
        return PeerList(peers=messages.peers(params.session))
