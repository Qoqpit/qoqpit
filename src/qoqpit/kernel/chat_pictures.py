"""The pictures a conversation shows, served to the page: one an event holds, kept by the
kernel, and an image file the conversation names, read on the session's place by the rule
the session's files are read by (`session_files`): under the session's folder only, links
resolved there, an image only, within `IMAGE_LIMIT`. Anything else is refused with the reason,
so that the page shows it as text."""

import base64
from pathlib import PurePosixPath
from typing import TYPE_CHECKING
from urllib.parse import quote

from pydantic import Field, ValidationError, model_validator

from qoqpit.kernel import session_files
from qoqpit.kernel.api.table import ApiModel
from qoqpit.kernel.chat_images import IMAGE_LIMIT
from qoqpit.kernel.chat_records import ChatEvent
from qoqpit.kernel.full_folders import full_record
from qoqpit.kernel.session_files import FileContent
from qoqpit.kernel.session_records import refused

if TYPE_CHECKING:
    from qoqpit.kernel.sessions import Sessions

OUTSIDE = "the file is outside the session's folder"


class ChatImageRead(ApiModel):
    """A picture of a session's conversation: the `index`th picture of the event `event`, or
    the file at `path`."""

    id: str
    event: str | None = None
    index: int = Field(default=0, ge=0)
    path: str | None = None
    """An image file the conversation names, as it names it: relative to the session's
    folder, or absolute and under it."""

    @model_validator(mode="after")
    def _one_picture(self) -> "ChatImageRead":
        if (self.event is None) == (self.path is None):
            raise ValueError("a picture is named by its event or by its path, not both")
        return self


class ChatPicture(ApiModel):
    mime: str
    size: int
    """In bytes."""
    large: bool
    """Too large to be shown; `data` is then null."""
    data: str | None
    """The picture, base64."""


def named(events: list[ChatEvent], path: str) -> bool:
    """Whether the conversation names `path`: in a message, or in what a tool was given."""
    written = {path, quote(path)}
    return any(name in event.text for event in events for name in written)


def under(path: str, folder: str, id: str) -> str:
    """`path` relative to the session's folder; one outside it is refused."""
    pure = PurePosixPath(path.removeprefix("file://"))
    if pure.is_absolute() and pure.is_relative_to(folder):
        pure = pure.relative_to(folder)
    elif pure.is_absolute() or path.startswith("~"):
        raise refused(OUTSIDE, id=id, path=path)
    return session_files.relative(str(pure), id)


async def picture(sessions: "Sessions", params: ChatImageRead) -> ChatPicture:
    record = sessions.record(params.id)
    chat = await sessions.chats.open(params.id)
    if params.path is None:
        event = chat.events[at] if (at := chat.index.get(params.event or "")) is not None else None
        # A waiting message shows the pictures attached to it before the agent takes it.
        event = event or next((w for w in chat.kept.waiting if w.id == params.event), None)
        if event is None or params.index >= len(event.images):
            raise refused("the conversation holds no such picture", id=params.id)
        image = event.images[params.index]
        if image.large:
            return ChatPicture(mime=image.mime, size=image.size, large=True, data=None)
        if (data := await sessions.chats.store.image(params.id, image.digest)) is None:
            raise refused("the picture is no longer kept", id=params.id)
        encoded = base64.b64encode(data).decode()
        return ChatPicture(mime=image.mime, size=image.size, large=False, data=encoded)
    if not named(chat.events, params.path):
        raise refused("the conversation does not name this file", id=params.id, path=params.path)
    record = await full_record(sessions, params.id)
    path = under(params.path, record.folder, params.id)
    found = await session_files.run(sessions, record, "read", path, "0", str(IMAGE_LIMIT))
    try:
        file = FileContent.model_validate_json(found)
    except ValidationError:
        raise refused("the computer did not return the file", id=params.id) from None
    if file.kind != "image":
        raise refused("the file is not an image", id=params.id, path=params.path)
    large = file.large or file.data is None or len(base64.b64decode(file.data)) > IMAGE_LIMIT
    shown = None if large else file.data
    return ChatPicture(mime=file.mime, size=file.size, large=large, data=shown)
