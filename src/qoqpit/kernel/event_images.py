"""The pictures a conversation holds, as a harness reads them from it: those the person sent
and those a tool gave the agent, each its type and its bytes."""

import base64
import binascii
import re
from dataclasses import dataclass, field

IMAGE_TYPES = frozenset({"image/png", "image/jpeg", "image/gif", "image/webp"})
"""The types of picture an event holds: those the agents read."""
DATA_ADDRESS = re.compile(r"data:([\w/.+-]+);base64,(.*)", re.DOTALL)


@dataclass(frozen=True)
class EventImage:
    """A picture of a conversation's event: its type, one of `IMAGE_TYPES`, and its bytes."""

    mime: str
    data: bytes = field(repr=False)


def event_image(mime: object, data: object) -> EventImage | None:
    """The picture of type `mime` whose bytes `data` holds in base64; None for another type or
    data that is not base64."""
    if mime not in IMAGE_TYPES or not isinstance(mime, str) or not isinstance(data, str):
        return None
    try:
        return EventImage(mime, base64.b64decode(data, validate=True))
    except (binascii.Error, ValueError):
        return None


def addressed_image(address: object) -> EventImage | None:
    """The picture a `data:` address holds in base64; None for any other address."""
    found = DATA_ADDRESS.fullmatch(address) if isinstance(address, str) else None
    return None if found is None else event_image(found[1], found[2])
