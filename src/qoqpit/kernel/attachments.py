"""The files a person attaches to a message (`kernel.sessions.attach`).

The page sends a file over its WebSocket in parts, which the kernel holds in memory until the
file is whole and forgets when the connection goes. The whole file is written to a folder of
the session on its place, the local computer and a remote one alike: a launch folder of its
own, outside the session's folder and any repository, removed with the session's other
launch folders when it ends (`session_end.discard`). A picture is kept beside the
conversation as well (`chat_images`), so that the chat shows it. Nothing is sent anywhere
else. The session's record names each folder; the conversation's kept state holds each file
(`Kept.attachments`), so that a message sent after a reload or a restart names it by its id.
"""

import base64
import binascii
import re
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from typing import TYPE_CHECKING
from uuid import uuid4
from weakref import WeakKeyDictionary

from pydantic import Field

from qoqpit.kernel import chat_images
from qoqpit.kernel.answer_lengths import command
from qoqpit.kernel.api.events import Connection
from qoqpit.kernel.api.table import (
    NEEDS_WEBSOCKET,
    ApiModel,
    Caller,
    Namespace,
    NoParams,
    RpcError,
)
from qoqpit.kernel.chat_files import ChatFile
from qoqpit.kernel.container_place import ContainerPlace
from qoqpit.kernel.event_images import IMAGE_TYPES, EventImage
from qoqpit.kernel.places import Place, PlaceError
from qoqpit.kernel.session_records import SessionRecord, refused

if TYPE_CHECKING:
    from qoqpit.kernel.sessions import Sessions

LIMIT = 25 * 1024 * 1024
"""The largest file attached, in bytes."""
PART = 4 * 1024 * 1024
"""The largest part of a file one call sends, in bytes, so that each fits a WebSocket message."""
UNITS = ("KB", "MB", "GB")
STEP = 1024
"""Bytes in a kilobyte, and kilobytes in a megabyte, as the page counts them."""
ONE_DIGIT = 10
"""Below this many of a unit, a size keeps a decimal."""
EXTENSIONS = {"image/png": "png", "image/jpeg": "jpg", "image/gif": "gif", "image/webp": "webp"}
UNSAFE = re.compile(r"[^A-Za-z0-9._-]")


def attachment_launch(session: str, file: str) -> str:
    """The launch whose folder of the place holds one file attached to the session."""
    return f"{session}-file-{file}"


def size_text(size: int) -> str:
    """A size as the page says it: `31 MB`, `4.2 MB`, `18 KB`."""
    if size < STEP:
        return f"{size} B"
    value, unit = size / STEP, 0
    while value >= STEP and unit < len(UNITS) - 1:
        value, unit = value / STEP, unit + 1
    if value < ONE_DIGIT and unit:
        return f"{value:.1f} {UNITS[unit]}"
    return f"{round(value)} {UNITS[unit]}"


def too_large(name: str, size: int) -> str:
    return f"{name} is {size_text(size)}. Files up to {size_text(LIMIT)} can be attached."


def kept_name(name: str, mime: str) -> str:
    """The file's own name made safe for a terminal and a path: no folder, nothing but
    letters, digits, `.`, `_` and `-`, and an extension from its type when it has none."""
    safe = re.sub(r"_+", "_", UNSAFE.sub("_", PurePosixPath(name.replace("\\", "/")).name))
    stem, dot, extension = safe.lstrip(".").rpartition(".")
    if not dot:
        stem, extension = extension, ""
    extension = extension[:12] or EXTENSIONS.get(mime, "")
    return (stem[:80] or "file") + (f".{extension}" if extension else "")


class AttachPart(ApiModel):
    """A part of a file to attach to a session's next message."""

    id: str
    upload: str = Field(pattern=r"^[A-Za-z0-9_-]{8,64}$")
    """The page's own key for the file, the same for each of its parts."""
    name: str = Field(min_length=1, max_length=255)
    mime: str = Field(default="", max_length=127)
    """Its type as the browser names it; empty when unknown."""
    size: int = Field(ge=1)
    """The whole file's size in bytes, at most `kernel.sessions.attachLimits`'s `size`."""
    offset: int = Field(default=0, ge=0)
    """Where this part starts: the bytes sent before it."""
    data: str
    """This part, at most `part` bytes, in base64."""


class Attached(ApiModel):
    received: int
    """The bytes of the file the kernel holds so far."""
    file: ChatFile | None = None
    """Once the file is whole and kept on the session's place: the file, to name by its id
    in `kernel.sessions.send`'s `files`."""


class AttachLimits(ApiModel):
    size: int
    """The largest file attached, in bytes."""
    part: int
    """The largest part of a file one call of `kernel.sessions.attach` sends, in bytes."""


@dataclass
class Upload:
    session: str
    name: str
    size: int
    data: bytearray = field(default_factory=bytearray)


@dataclass
class Attachments:
    sessions: "Sessions"
    uploads: "WeakKeyDictionary[Connection, dict[str, Upload]]" = field(
        default_factory=WeakKeyDictionary
    )

    async def attach(self, params: AttachPart, connection: Connection) -> Attached:
        record = self.sessions.record(params.id)
        if record.ended is not None:
            raise refused("the session has ended", id=params.id)
        if params.size > LIMIT:
            raise refused(too_large(params.name, params.size), id=params.id)
        try:
            part = base64.b64decode(params.data, validate=True)
        except (binascii.Error, ValueError):
            raise refused("the part is not base64", id=params.id) from None
        pending = self.uploads.setdefault(connection, {})
        upload = pending.pop(params.upload, None)
        if upload is None and params.offset == 0:
            upload = Upload(params.id, params.name, params.size)
        if upload is None or (upload.session, upload.name, upload.size, len(upload.data)) != (
            params.id,
            params.name,
            params.size,
            params.offset,
        ):
            raise refused("the part does not follow the one before; attach the file again")
        if len(part) > PART or params.offset + len(part) > params.size:
            raise refused("the part is larger than its file or its limit; attach it again")
        upload.data += part
        if len(upload.data) < upload.size:
            pending[params.upload] = upload
            return Attached(received=len(upload.data))
        return Attached(received=upload.size, file=await self.store(record, upload, params.mime))

    def place(self, record: SessionRecord) -> Place:
        """Where the session's agent runs, or its place while it does not."""
        live = self.sessions.live.get(record.id)
        if live is not None and live.place is not None:
            return live.place
        self.sessions.sources.require_place_running(record.place)
        place = self.sessions.sources.place(record.place)
        if isinstance(place, ContainerPlace):
            raise refused("the session's container does not run; resume it first", id=record.id)
        return place

    async def store(self, record: SessionRecord, upload: Upload, mime: str) -> ChatFile:
        id, name, data = uuid4().hex[:12], kept_name(upload.name, mime), bytes(upload.data)
        place = self.place(record)
        try:
            folder = await place.prepare(attachment_launch(record.id, id), {name: data})
        except (OSError, PlaceError, ValueError) as error:
            reason = f"{upload.name} could not be stored on the session's computer: {error}"
            raise refused(reason, id=record.id) from None
        image = None
        if mime in IMAGE_TYPES:
            picture = EventImage(mime, data)
            await self.sessions.chats.store.keep_pictures(record.id, [picture])
            image = chat_images.shown([picture])[0]
        path = f"{folder}/{name}"
        file = ChatFile(id=id, name=name, mime=mime, size=len(data), path=path, image=image)
        async with self.sessions.record_lock:
            newest = self.sessions.record(record.id)
            listed = newest.model_copy(update={"attachments": [*newest.attachments, id]})
            await self.sessions.keep_records({**self.sessions.records, record.id: listed})
        chat = await self.sessions.chats.open(record.id)
        await self.sessions.chats.store.attach(record.id, chat, file)
        return file


async def given_files(
    sessions: "Sessions", id: str, text: str, ids: list[str]
) -> tuple[ChatFile, ...]:
    """The files a message names by their ids, in its order; a file not attached to the
    session, or files with a command, are refused."""
    if not ids:
        return ()
    if command(text):
        raise refused("a command is sent without files", id=id)
    kept = (await sessions.chats.open(id)).kept.attachments
    if missing := [file for file in ids if file not in kept]:
        reason = "a file is not attached to this session; attach it again"
        raise refused(reason, id=id, file=missing[0])
    return tuple(kept[file] for file in ids)


def declare(kernel: Namespace, sessions: "Sessions") -> None:
    attachments = Attachments(sessions)

    @kernel.method("sessions.attach")
    async def attach(params: AttachPart, caller: Caller) -> Attached:
        """Attach a file to a session's next message, sent in parts of at most `part` bytes in
        order, each with the same `upload` key (WebSocket only, so the page alone sends files).
        Once whole, it is kept in a folder of the session on its place, outside the session's
        folder, until the session ends, and named in the answer; a picture is also kept beside
        the conversation. A file over the limit, or one that could not be stored, is refused
        with the reason."""
        if caller.connection is None:
            raise RpcError(NEEDS_WEBSOCKET, "Attaching a file needs the WebSocket")
        return await attachments.attach(params, caller.connection)

    @kernel.method("sessions.attachLimits")
    async def limits(_params: NoParams) -> AttachLimits:
        """The largest file `kernel.sessions.attach` takes and the largest part of one."""
        return AttachLimits(size=LIMIT, part=PART)
