"""The optional harness capability for keeping and reopening an owned conversation, and for
removing a copy of one that the harness made (`DiscardingHarness`)."""

import base64
import json
from collections.abc import Mapping
from contextlib import suppress
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from typing import ClassVar, Protocol, runtime_checkable

import anyio

from qoqpit.kernel.copy_destinations import MAX_COPY_FILE_BYTES
from qoqpit.kernel.harnesses import HarnessError
from qoqpit.kernel.places import Place, PlaceError

TOOL = (Path(__file__).parents[1] / "remote" / "native_files.py").read_text(encoding="utf-8")
TIME_LIMIT = 25


@dataclass(frozen=True)
class NativeConversation:
    session: str
    conversation: str
    folder: str
    proot_home: str | None = None


@runtime_checkable
class NativeHistory(Protocol):
    async def export_history(
        self, conversation: NativeConversation, place: Place
    ) -> Mapping[str, bytes]:
        """Return only files needed to resume this conversation. An empty set means absent."""
        ...

    async def import_history(
        self, conversation: NativeConversation, place: Place, files: Mapping[str, bytes]
    ) -> None:
        """Prepare this conversation for resume, keeping any existing valid native history."""
        ...


@dataclass(frozen=True)
class NativeFileLayout:
    environment: str
    fallback: str
    primary: str
    auxiliary: tuple[str, ...] = ()
    copy_folders: tuple[str, ...] = ()
    """Folders that hold only a copy of a conversation, removed whole with its files when a
    side chat or fork made in that copy fails."""


class NativeFileHistory:
    """Copy only the files matching the conversation and its harness's user settings layout;
    remove a copy the harness made with the folders that hold only it."""

    native_layout: ClassVar[NativeFileLayout]

    def _history_command(
        self, mode: str, conversation: NativeConversation, argument: str
    ) -> list[str]:
        layout = self.native_layout
        return [
            "python3",
            "-I",
            "-c",
            TOOL,
            mode,
            conversation.conversation,
            layout.environment,
            layout.fallback,
            layout.primary,
            json.dumps(layout.auxiliary),
            argument,
            *([conversation.proot_home] if conversation.proot_home is not None else []),
        ]

    async def export_history(
        self, conversation: NativeConversation, place: Place
    ) -> Mapping[str, bytes]:
        limit = (MAX_COPY_FILE_BYTES * 3) // 4
        command = self._history_command("read", conversation, str(limit))
        result = await place.run(command, TIME_LIMIT)
        if result.exit_code != 0:
            raise HarnessError("the native conversation could not be read on its place")
        try:
            files = json.loads(result.stdout)
            return {name: base64.b64decode(value, validate=True) for name, value in files.items()}
        except (ValueError, TypeError, AttributeError):
            raise HarnessError("the place returned invalid native history") from None

    async def discard_copy(self, copy: NativeConversation, place: Place) -> None:
        folders = json.dumps(self.native_layout.copy_folders)
        result = await place.run(self._history_command("remove", copy, folders), TIME_LIMIT)
        if result.exit_code != 0:
            raise HarnessError("the copy of the conversation could not be removed from its place")

    async def import_history(
        self, conversation: NativeConversation, place: Place, files: Mapping[str, bytes]
    ) -> None:
        stage = "native-" + sha256(conversation.session.encode()).hexdigest()[:32]
        content = json.dumps(
            {name: base64.b64encode(value).decode() for name, value in files.items()}
        )
        try:
            folder = await place.prepare(stage, {"history.json": content.encode()})
            command = self._history_command("install", conversation, f"{folder}/history.json")
            result = await place.run(command, TIME_LIMIT)
            if result.exit_code != 0:
                raise HarnessError(
                    "the native conversation history is missing or could not be installed"
                )
        finally:
            with anyio.CancelScope(shield=True), suppress(PlaceError, OSError):
                await place.discard(stage)
