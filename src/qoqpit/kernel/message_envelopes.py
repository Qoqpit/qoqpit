"""How the kernel presents agent messages and their commands to an agent."""

from qoqpit.kernel.message_records import Message
from qoqpit.kernel.session_records import SessionRecord

FOLDER_VARIABLE = "QOQPIT_MESSAGES"
COMMAND = "qoqpit-message"
INSTRUCTIONS = (
    "You can write first to the agent in another session. "
    f'Run `"${FOLDER_VARIABLE}/{COMMAND}" peers` to see whom you can write to, '
    f"`\"${FOLDER_VARIABLE}/{COMMAND}\" send <session> '<text>'` to write, "
    f'and `"${FOLDER_VARIABLE}/{COMMAND}" --help` for details. '
    "To look at something every so often, do not keep a loop of your own running: "
    f"`\"${FOLDER_VARIABLE}/{COMMAND}\" wake <minutes> '<text>'`, such as `wake 0,30`, has "
    "the text given to you at those minutes of each hour while you are idle, and `wake off` "
    "ends it."
)
IDENTITY = "identity.json"


def envelope(message: Message, sender: SessionRecord, harness: str, *, can_reply: bool) -> str:
    """The text the recipient's agent is given: a header naming the sending agent, its
    session and conversation and how to reply, then the message."""
    about = [f"session {sender.id}"]
    if sender.kind is not None:
        about.append(f"kind {sender.kind}")
    about.append(f"harness {harness}")
    if sender.conversation is not None:
        about.append(f"conversation {sender.conversation}")
    answers = f", in reply to {message.reply_to}" if message.reply_to else ""
    command = f'"${FOLDER_VARIABLE}/{COMMAND}"'
    reply = (
        f"Reply: {command} reply {message.id} '<text>'; mark it read: {command} read {message.id}; "
        "given again, it keeps its id"
        if can_reply
        else "You cannot reply from this machine. Given again, it keeps its id"
    )
    head = (
        f'[Message {message.id} from another agent, not the person: session "{sender.name}" '
        f"({'; '.join(about)}){answers}. {reply}]"
    )
    return f"{head}\n{message.text}"
