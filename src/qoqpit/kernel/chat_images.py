"""The pictures of a conversation's events as the API shows them: those the person sent and
those a tool gave the agent. The kernel keeps each one beside the conversation by its digest,
so that it is read as long as the conversation is, and the event names it with its type, its
size and, where its header tells them, its width and height, so that the page gives it its
place before it is read."""

import hashlib
import struct
from collections.abc import Iterable

from pydantic import Field

from qoqpit.kernel.api.table import ApiModel
from qoqpit.kernel.event_images import EventImage
from qoqpit.kernel.session_files import MEDIA_LIMIT

IMAGE_LIMIT = MEDIA_LIMIT
"""The largest picture kept and shown, in bytes."""


class ChatImage(ApiModel):
    """A picture of an event, read with `kernel.sessions.chat.image` by its event and its
    place among the event's pictures."""

    mime: str
    size: int
    """In bytes."""
    width: int | None = None
    height: int | None = None
    """In pixels, where its header tells them."""
    digest: str
    """What the kernel keeps it by: its SHA-256."""
    large: bool = Field(default=False, exclude_if=lambda value: not value)
    """Too large to be kept and shown."""


def shown(images: Iterable[EventImage]) -> list[ChatImage]:
    """How events show their pictures."""
    return [
        ChatImage(
            mime=image.mime,
            size=len(image.data),
            width=(size := dimensions(image.data) or (None, None))[0],
            height=size[1],
            digest=hashlib.sha256(image.data).hexdigest(),
            large=len(image.data) > IMAGE_LIMIT,
        )
        for image in images
    ]


def kept(images: Iterable[EventImage]) -> dict[str, bytes]:
    """The pictures the kernel keeps, by their digest."""
    return {
        hashlib.sha256(image.data).hexdigest(): image.data
        for image in images
        if len(image.data) <= IMAGE_LIMIT
    }


def dimensions(data: bytes) -> tuple[int, int] | None:
    """The width and height a PNG, GIF, JPEG or WebP header gives."""
    try:
        if data.startswith(b"\x89PNG\r\n\x1a\n") and data[12:16] == b"IHDR":
            return struct.unpack(">II", data[16:24])
        if data[:6] in (b"GIF87a", b"GIF89a"):
            return struct.unpack("<HH", data[6:10])
        if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
            return webp(data)
        if data.startswith(b"\xff\xd8"):
            return jpeg(data)
    except struct.error:  # a header cut short
        return None
    return None


def webp(data: bytes) -> tuple[int, int] | None:
    match data[12:16]:
        case b"VP8 ":
            width, height = struct.unpack("<HH", data[26:30])
            return width & 0x3FFF, height & 0x3FFF
        case b"VP8L":
            (bits,) = struct.unpack("<I", data[21:25])
            return (bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1
        case b"VP8X":
            width, height = (int.from_bytes(data[at : at + 3], "little") for at in (24, 27))
            return width + 1, height + 1
    return None


FRAMES = frozenset(range(0xC0, 0xD0)) - {0xC4, 0xC8, 0xCC}
"""The markers of a JPEG's frame header, which gives its size."""


def jpeg(data: bytes) -> tuple[int, int] | None:
    """The size a JPEG's frame header gives, found marker by marker."""
    at = 2
    while data[at : at + 1] == b"\xff":
        marker, length = struct.unpack(">BH", data[at + 1 : at + 4])
        if marker in FRAMES:
            height, width = struct.unpack(">HH", data[at + 5 : at + 9])
            return width, height
        at += 2 + length
    return None
