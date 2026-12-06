"""Client-chosen identities for durable session operations."""

import json
from hashlib import sha256
from typing import Annotated

from pydantic import StringConstraints

OperationKey = Annotated[str, StringConstraints(min_length=1, max_length=128, pattern=r"\S")]


def fingerprint(value: object) -> str:
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
