"""What is kept of a session, in `sessions.json` of the data directory, and how the
API shows it."""

import logging
import re
from collections.abc import Collection
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, StringConstraints, ValidationError

from qoqpit.kernel.api.table import REFUSED, ApiModel, RpcError
from qoqpit.kernel.data import read_json, write_json
from qoqpit.kernel.harnesses import Launch, WaitingFor
from qoqpit.kernel.model_sources import OWN_LOGIN

log = logging.getLogger(__name__)

SESSIONS_FILE = "sessions.json"

SessionState = Literal["starting", "working", "idle", "waiting", "interrupted", "unknown", "ended"]
Name = Annotated[str, StringConstraints(min_length=1, max_length=200, pattern=r"^[^\n]*\S[^\n]*$")]
"""A session's name: one line of at most 200 characters, not only spaces."""


def now() -> datetime:
    return datetime.now(UTC)


def refused(reason: str, **data: str) -> RpcError:
    """A refusal in the session's current state, with the reason."""
    return RpcError(REFUSED, "Refused", {"reason": reason, **data})


class StoredLaunch(ApiModel):
    command: list[str]
    folder: str
    environment: dict[str, str] = Field(default_factory=dict)
    conversation: str | None = None

    @classmethod
    def of(cls, launch: Launch, secret: Collection[str] = ()) -> "StoredLaunch":
        """What is kept of `launch`: all of it but the environment variables `secret`."""
        return cls(
            command=list(launch.command),
            folder=launch.folder,
            environment={k: v for k, v in launch.environment.items() if k not in secret},
            conversation=launch.conversation,
        )

    def launch(self) -> Launch:
        return Launch(self.command, self.folder, self.environment, self.conversation)


class SessionRecord(ApiModel):
    """What is kept of a session."""

    id: str
    name: str
    harness: str
    place: str
    kind: str | None = None
    kind_version: str | None = None
    """The version of the kind's instructions the session started with; None in a
    record kept before versions were."""
    command_instructions: str | None = None
    """The guidance for installed commands that was appended at creation."""
    folder: str
    source: str = OWN_LOGIN
    """The model source the session was created with, and is resumed with."""
    model: str | None = None
    """The model asked for; None for the harness's own default."""
    answered: str | None = None
    """The model that wrote the newest reply; None before the first."""
    conversation: str | None = None
    """The harness's id of the session's conversation, once known."""
    terminal: str | None = None
    launch: StoredLaunch | None = None
    """What was last run, to open the session again after a restart."""
    created: datetime
    active: datetime
    """When the session last changed or was given a message."""
    ended: datetime | None = None


class SessionInfo(ApiModel):
    id: str
    name: str
    harness: str
    place: str
    kind: str | None
    kind_version: str | None
    folder: str
    source: str
    model: str | None
    answered: str | None
    warning: str | None
    """Shown to the person: a model other than the one asked for wrote the newest reply."""
    conversation: str | None
    terminal: str | None
    created: datetime
    active: datetime
    state: SessionState
    waiting_for: WaitingFor | None = None
    since: datetime
    """When the state began."""
    reason: str | None = None
    """Why the session is interrupted, or why its state is unknown."""


DATED = r"(?:-\d{8}|-\d{4}-\d{2}-\d{2})?"
"""The date a model's dated id may end in, `-20261001` or `-2026-10-01`."""


def same_model(asked: str, answered: str) -> bool:
    """Whether the reply's model is the one asked for: that name, or its dated id."""
    return re.fullmatch(re.escape(asked) + DATED, answered) is not None


def warning(record: SessionRecord) -> str | None:
    if record.model is None or record.answered is None:
        return None
    if same_model(record.model, record.answered):
        return None
    return f"{record.model} was asked for, but the newest reply came from {record.answered}"


class SessionRemoved(ApiModel):
    id: str


class NewSession(ApiModel):
    harness: str | None = None
    """The harness; without it, the kind's own."""
    place: str
    folder: str
    name: Name | None = None
    kind: str | None = None
    """A kind of agent, whose instructions the session starts with."""
    source: str | None = None
    """The model source; the setting kernel.sessions.source without it."""
    model: str | None = None
    """One of the source's models for the harness; without it, the setting
    kernel.sessions.model when the source gives that model, else the harness's default."""
    message: str | None = None
    """A first message for the agent, sent once it runs."""


class SessionInstructions(ApiModel):
    kind: str | None
    version: str | None
    text: str | None
    """The instructions the session started with; None without a kind."""
    files: list[str]
    """The paths of the kind's reference material it started with."""


def load(data: Path) -> dict[str, SessionRecord]:
    """The records kept in `data`; one that cannot be read is left out, and only its id
    and the number of its problems are logged, since a record may hold secrets."""
    records = {}
    for number, entry in enumerate(read_json(data / SESSIONS_FILE).get("sessions", [])):
        try:
            record = SessionRecord.model_validate(entry)
        except ValidationError as error:
            id = entry.get("id") if isinstance(entry, dict) else None
            known = id if isinstance(id, str) and id.isalnum() else f"number {number}"
            log.warning(
                "session record %s in %s is unreadable: %d problems",
                known,
                SESSIONS_FILE,
                error.error_count(),
            )
            continue
        records[record.id] = record
    return records


def save(data: Path, records: dict[str, SessionRecord]) -> None:
    content = {"sessions": [record.model_dump(mode="json") for record in records.values()]}
    write_json(data / SESSIONS_FILE, content)
