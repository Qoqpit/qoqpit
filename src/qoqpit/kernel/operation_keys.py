"""Client-chosen identities for durable session operations."""

import json
from hashlib import sha256
from typing import Annotated

from pydantic import StringConstraints

from qoqpit.kernel.api.table import ApiModel

OperationKey = Annotated[str, StringConstraints(min_length=1, max_length=128, pattern=r"\S")]


class StartOperation(ApiModel):
    """The key an operation that starts a session was asked with, and a fingerprint of what
    it asked."""

    key: OperationKey
    intent: str
    finished: bool = False


def fingerprint(value: object) -> str:
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
