"""The local installation identity and last accepted revision at each destination."""

import re
from dataclasses import dataclass, field, replace
from datetime import datetime
from hashlib import sha256
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from qoqpit.kernel.copy_destinations import CopyChangedError, CopyHead
from qoqpit.kernel.data import read_object

INSTALLATION = "copy-installation.json"
_DIGEST = re.compile(r"[0-9a-f]{64}")


def address_key(destination: str, address: str) -> str:
    return sha256(f"{destination}\0{address}".encode()).hexdigest()


def copy_id(value: Any) -> str:
    if not isinstance(value, str):
        raise TypeError("a copy identity must be a UUID")
    return UUID(hex=value).hex


def _key(value: object) -> str | None:
    if value is not None and (not isinstance(value, str) or not _DIGEST.fullmatch(value)):
        raise ValueError("invalid copy destination identity")
    return value


@dataclass(frozen=True)
class LastCopy:
    at: datetime
    secrets: bool
    omitted: tuple[str, ...]

    @classmethod
    def read(cls, value: Any) -> "LastCopy":
        at = datetime.fromisoformat(value["at"])
        secrets, omitted = value["secrets"], value["omitted"]
        if at.tzinfo is None or type(secrets) is not bool or not isinstance(omitted, list):
            raise ValueError("invalid copy result")
        if any(not isinstance(path, str) or not path for path in omitted):
            raise ValueError("invalid omitted copy paths")
        return cls(at, secrets, tuple(omitted))

    def record(self) -> dict[str, Any]:
        return {"at": self.at.isoformat(), "secrets": self.secrets, "omitted": list(self.omitted)}


@dataclass(frozen=True)
class Position:
    revision: str | None
    pending: str | None = None
    saved: LastCopy | None = None
    failure: str | None = None

    @classmethod
    def read(cls, value: Any) -> "Position":
        revision, pending = value["revision"], value.get("pending")
        if any(
            part is not None and (not isinstance(part, str) or not part)
            for part in (revision, pending)
        ):
            raise ValueError("invalid copy revision")
        saved, failure = value.get("saved"), value.get("failure")
        if failure is not None and not isinstance(failure, str):
            raise ValueError("invalid copy failure")
        return cls(revision, pending, LastCopy.read(saved) if saved is not None else None, failure)

    def record(self) -> dict[str, Any]:
        return {
            "revision": self.revision,
            "pending": self.pending,
            "saved": self.saved.record() if self.saved is not None else None,
            "failure": self.failure,
        }


@dataclass(frozen=True)
class CopyState:
    installation: str = field(default_factory=lambda: uuid4().hex)
    destinations: dict[str, Position] = field(default_factory=dict)
    restored_from: str | None = None
    suspended: str | None = None

    @classmethod
    def read(cls, data: Path) -> "CopyState | None":
        path = data / INSTALLATION
        try:
            value = read_object(path)
            if not value and not path.exists(follow_symlinks=False):
                return None
            destinations = {
                key: Position.read(position)
                for key, position in value.get("destinations", {}).items()
                if _key(key) is not None
            }
            return cls(
                copy_id(value["installation"]),
                destinations,
                _key(value.get("restored_from")),
                _key(value.get("suspended")),
            )
        except (ValueError, KeyError, TypeError, AttributeError):
            raise CopyChangedError(
                "Check the data folder because its local copy identity is unreadable."
            ) from None

    def record(self) -> dict[str, Any]:
        return {
            "installation": self.installation,
            "destinations": {key: position.record() for key, position in self.destinations.items()},
            "restored_from": self.restored_from,
            "suspended": self.suspended,
        }

    def positioned(self, key: str, position: Position) -> "CopyState":
        return replace(self, destinations={**self.destinations, key: position})

    def configuration(self, key: str) -> None:
        if self.suspended == key or self.restored_from not in (None, key):
            raise CopyChangedError(
                "Choose a backup repository in Settings after restoring this copy."
            )

    def verify(self, key: str, latest: CopyHead | None) -> None:
        if latest is not None and latest.installation != self.installation:
            raise CopyChangedError(
                "Choose another destination because this one holds another installation's copy."
            )
        position = self.destinations.get(key, Position(None))
        revision = latest.revision if latest is not None else None
        own_write = revision is not None and revision == position.pending
        if position.revision != revision and not own_write:
            raise CopyChangedError("Check the latest copy because the destination moved.")
