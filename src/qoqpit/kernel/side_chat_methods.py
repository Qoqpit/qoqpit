"""The public API of side chats, `kernel.sideChats.*` and their event (`side_chats.py`)."""

from qoqpit.kernel.api.table import ApiModel, Namespace, NoParams
from qoqpit.kernel.sessions import Sessions
from qoqpit.kernel.side_chats import SideChat, SideChatList
from qoqpit.kernel.usage import UsageBook


class SideChatOf(ApiModel):
    """A session, for `open`, or a side chat, for the others, by its id."""

    id: str


def declare(kernel: Namespace, sessions: Sessions, usage: UsageBook) -> None:
    """Declare `kernel.sideChats.*`, from `kernel.sessions.*` (session_methods.py)."""
    side_chats = sessions.side_chats
    side_chats.forget_usage = usage.forget
    usage.copied = side_chats.copied
    kernel.topic(
        "sideChats.changed",
        SideChat,
        "A side chat was opened, its state changed, it sent a summary back or it was closed.",
    )

    @kernel.method("sideChats.list")
    async def list_side_chats(_params: NoParams) -> SideChatList:
        """Every side chat of every session, the oldest first, closed ones too until their
        session is removed. A side chat's conversation is `kernel.sessions.chat` of its id,
        and the person writes and stops it with `kernel.sessions.send` and `stop`. With
        the harnesses whose sessions offer one."""
        return side_chats.listed()

    @kernel.method("sideChats.open", finish_on_disconnect=True)
    async def open_side_chat(params: SideChatOf) -> SideChat:
        """Open a side chat beside the session `id`, or give the one it has open.

        Its agent starts in a copy of the session's conversation as it stands now, with the
        session's harness, model source, model, effort and kind, and is told that it is a
        copy for a side discussion that must not carry on the session's work; the session
        goes on untouched. It is no session of `kernel.sessions.list` and no peer of the
        agents' messaging, and it may write the session's notes. Refused for a session that
        ended or whose conversation has not begun, and when its harness cannot copy a
        conversation.
        """
        return await side_chats.open(params.id)

    @kernel.method("sideChats.sendBack", finish_on_disconnect=True)
    async def send_back(params: SideChatOf) -> SideChat:
        """Have the side chat `id` write a complete summary of what was settled in it and,
        once written, give it to its session's agent as one message from the side chat.

        The summary goes through the session's waiting queue, in order with the person's
        messages, and is given once; `sendBack` says whether it is being written, was sent,
        or why it failed. Refused for a closed side chat.
        """
        return await side_chats.send_back(params.id)

    @kernel.method("sideChats.close", finish_on_disconnect=True)
    async def close(params: SideChatOf) -> SideChat:
        """End the side chat `id`'s agent; its conversation stays readable until its
        session is removed."""
        return await side_chats.close(params.id)
