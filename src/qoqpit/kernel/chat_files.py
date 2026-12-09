"""The files a person gives an agent with a message, as the conversation shows them and as the
agent is given them: each one's path on the session's place, followed by a space, before the
words, the way a person drops a file into the agent's terminal, all in one message. A picture
among them is also kept beside the conversation (`chat_images`), so that the chat shows it."""

import re
from collections.abc import Sequence

from qoqpit.kernel.api.table import ApiModel
from qoqpit.kernel.chat_images import ChatImage

PLAIN_PATH = re.compile(r"[A-Za-z0-9_./~+@%=:,-]+")
"""A path a terminal's program reads as one word without quotes."""


class ChatFile(ApiModel):
    """A file given to the agent with a message, kept on the session's place
    (`kernel.sessions.attach`) until the session ends."""

    id: str
    name: str
    """The file's name as it is kept: letters, digits, `.`, `_` and `-`."""
    mime: str
    """Its type as the browser named it; empty when unknown."""
    size: int
    """In bytes."""
    path: str
    """Where it is kept on the session's place, as the agent is given it."""
    image: ChatImage | None = None
    """For a picture: as the conversation shows it, read with `kernel.sessions.chat.image`."""


def typed_path(path: str) -> str:
    """A path as one word for a terminal's program: as it is, or in single quotes."""
    if PLAIN_PATH.fullmatch(path):
        return path
    return "'" + path.replace("'", "'\\''") + "'"


def given_words(text: str, files: Sequence[ChatFile]) -> str:
    """What the agent is given for `text` and `files`: each file's path and a space, then the
    words; the paths alone for files without words."""
    head = "".join(f"{typed_path(file.path)} " for file in files)
    return f"{head}{text}" if text else head.rstrip(" ")


def without_files(text: str, files: Sequence[ChatFile]) -> str:
    """A message's words as the person wrote them, without the files' paths before them."""
    if not files:
        return text
    head = given_words("", files)
    if text == head:
        return ""
    return text.removeprefix(f"{head} ")


def pictures(files: Sequence[ChatFile]) -> list[ChatImage]:
    """The pictures among a message's files, as its event shows them."""
    return [file.image for file in files if file.image is not None]
