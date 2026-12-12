"""What a session keeps of its kind of agent: the instructions and reference material it
started with, kept by their version in `agent-kind-versions/` of the data directory, so
that a resume gets them even after the kind's file changed or went, and handed to the
session's place in a folder of their own, the launch `<session>-kind`.

Sessions keep the version from Task 11 on; a record kept before it has a kind and no
version, and is resumed with its kind as it is then.
"""

import base64
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path

import anyio.to_thread

from qoqpit.kernel.agent_kind_list import AgentKinds
from qoqpit.kernel.agent_kinds import AgentKindStart, version
from qoqpit.kernel.api.table import ApiModel
from qoqpit.kernel.data import DataWriter, read_json
from qoqpit.kernel.harnesses import LaunchRequest
from qoqpit.kernel.places import Place
from qoqpit.kernel.session_records import SessionInstructions, SessionRecord

VERSIONS = "agent-kind-versions"
INSTRUCTIONS = "instructions.md"
REFERENCE = "reference"


def kind_launch(session: str) -> str:
    """The launch whose folder of the place holds the session's kind's files."""
    return f"{session}-kind"


class KindContent(ApiModel):
    """A kind's instructions and reference material at one version, the same for every
    kind that has them; what is kept in `agent-kind-versions/`."""

    version: str
    instructions: str
    files: dict[str, str]
    """The reference material, base64 by relative path."""

    def handed(self) -> dict[str, bytes]:
        """The files handed to the place: the instructions and the reference material."""
        files = {INSTRUCTIONS: self.instructions.encode()}
        for name, data in self.files.items():
            files[f"{REFERENCE}/{name}"] = base64.b64decode(data)
        return files


@dataclass(frozen=True)
class KindSnapshot:
    """A session's kind: its own id, and the content it starts with."""

    kind: str
    harness: str | None
    """The kind's harness when it was taken for a new session; None when read back."""
    content: KindContent

    @property
    def version(self) -> str:
        return self.content.version


@dataclass
class SessionKinds:
    data: Path | None
    kinds: AgentKinds
    writer: DataWriter
    prepare_commands: Callable[
        [SessionRecord, Place], Awaitable[tuple[dict[str, str], str | None]]
    ] = field(init=False)
    _kept: dict[str, KindContent] = field(default_factory=dict)

    def _file(self, version: str) -> Path | None:
        return None if self.data is None else self.data / VERSIONS / f"{version}.json"

    async def start_message(self, id: str | None) -> str | None:
        """The first message a session of the kind `id` opens with, if the kind has one."""
        if id is None:
            return None
        kind = await self.kinds.ready(id)
        return kind.start if isinstance(kind, AgentKindStart) else None

    async def take(self, id: str) -> KindSnapshot:
        """The kind `id` as it is now; kept by its version once a session is launched in it."""
        kind = await self.kinds.ready(id)
        instructions, files = await kind.instructions(), dict(await kind.files())
        content = KindContent(
            version=version(instructions, files),
            instructions=instructions,
            files={name: base64.b64encode(data).decode() for name, data in files.items()},
        )
        return KindSnapshot(id, kind.harness, content)

    async def started_with(self, record: SessionRecord) -> KindSnapshot | None:
        """The kind the session started in, at the version it started with; LookupError
        when that version is no longer kept."""
        if record.kind is None:
            return None
        if record.kind_version is None:
            return await self.take(record.kind)
        content = self._kept.get(record.kind_version)
        file = self._file(record.kind_version)
        if content is None and file is not None:
            kept = await anyio.to_thread.run_sync(read_json, file)
            content = KindContent.model_validate(kept, extra="allow") if kept else None
        if content is None:
            raise LookupError(f"the instructions of {record.kind} it started with are gone")
        self._kept[content.version] = content
        return KindSnapshot(record.kind, None, content)

    async def instructions(self, record: SessionRecord) -> SessionInstructions:
        """What `started_with` gives, as the API shows it."""
        snapshot = await self.started_with(record)
        if snapshot is None:
            return SessionInstructions(kind=None, version=None, text=None, files=[])
        return SessionInstructions(
            kind=snapshot.kind,
            version=snapshot.version,
            text=snapshot.content.instructions,
            files=sorted(snapshot.content.files),
        )

    async def request(
        self,
        place: Place,
        record: SessionRecord,
        snapshot: KindSnapshot | None,
    ) -> tuple[LaunchRequest, dict[str, str], str | None]:
        """The launch request, with the session's start choices, the saved kind's material
        and the command guidance; a new conversation after a switch of the session's agent
        also gets the words that point it at the earlier one."""
        environment, guidance = await self.prepare_commands(record, place)
        command_instructions = (
            guidance if record.conversation is None else record.command_instructions
        )
        switch = record.switch
        if record.conversation is None and switch is not None and switch.pointer is not None:
            command_instructions = "\n\n".join(filter(None, (command_instructions, switch.pointer)))
        instructions, files = None, {}
        if snapshot is not None:
            await self._keep(snapshot.content)
            instructions, files = snapshot.content.instructions, snapshot.content.handed()
        if command_instructions is not None:
            instructions = "\n\n".join(filter(None, (instructions, command_instructions)))
            if files:
                files[INSTRUCTIONS] = instructions.encode()
        folder = await place.prepare(kind_launch(record.id), files) if files else None
        request = LaunchRequest(
            record.id,
            record.folder,
            instructions=instructions,
            resume=record.conversation,
            kind_folder=folder,
            model=record.model,
            effort=record.asked_effort,
            permission_mode=record.permission_mode,
            compact=record.compact,
        )
        return request, environment, command_instructions

    async def _keep(self, content: KindContent) -> None:
        def accept(_: None) -> None:
            self._kept[content.version] = content

        file = self._file(content.version)
        if file is None:
            accept(None)
        else:
            data = content.model_dump(mode="json")
            await self.writer.commit(lambda files: files.new_json(file, data), accept=accept)

    async def forget(self, version: str | None, records: dict[str, SessionRecord]) -> None:
        """Drop a kept version that no session's record names any more."""
        if version is None or any(r.kind_version == version for r in records.values()):
            return

        def accept(_: None) -> None:
            self._kept.pop(version, None)

        file = self._file(version)
        if file is None:
            accept(None)
        else:
            await self.writer.commit(lambda files: files.remove(file), accept=accept)
