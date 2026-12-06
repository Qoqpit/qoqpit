"""A plugin's own JSON files and their place in a future copy of the data."""

import re
from copy import deepcopy
from pathlib import Path

import anyio.to_thread
from pydantic import JsonValue

from qoqpit.kernel.data import DataWriter, KeptFiles, read_object
from qoqpit.kernel.ssh_place import ssh_identity

_NAME = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}")


class PluginStore:
    """JSON objects in a plugin's own folder, with copying enabled per file."""

    def __init__(self, folder: Path | None, writer: DataWriter) -> None:
        self._folder = folder
        self._writer = writer
        self._memory: dict[tuple[str, str], dict[str, JsonValue]] = {}

    def _checked(self, *parts: str) -> Path:
        folder = self._folder
        if folder is None:
            raise RuntimeError("the plugin has no data folder")
        path = folder.joinpath(*parts)
        expected = folder.parent.parent.resolve() / folder.parent.name / folder.name
        if path.resolve() != expected.joinpath(*parts):
            raise ValueError(f"{path} leads outside the plugin store")
        return path

    def _entry(self, name: str, *, copy: bool) -> tuple[str, str]:
        if not _NAME.fullmatch(name):
            raise ValueError("a plugin store entry needs a plain file name")
        return "kept" if copy else "private", name

    async def read(self, name: str, *, copy: bool = False) -> dict[str, JsonValue]:
        """Read an object, or an empty object when the entry is absent."""
        entry = self._entry(name, copy=copy)
        if self._folder is None:
            return deepcopy(self._memory.get(entry, {}))
        return await anyio.to_thread.run_sync(lambda: read_object(self._checked(*entry)))

    async def write(self, name: str, content: dict[str, JsonValue], *, copy: bool = False) -> None:
        """Replace an entry as a whole; `copy` selects the files eligible to be copied."""
        entry = self._entry(name, copy=copy)
        if self._folder is None:
            self._memory[entry] = deepcopy(content)
        else:
            await self._writer.commit(lambda files: self._write(entry, content, files))

    def _write(
        self, entry: tuple[str, str], content: dict[str, JsonValue], files: KeptFiles
    ) -> None:
        path = self._checked(*entry)
        read_object(path)
        files.json(path, content)

    async def remove(self, name: str, *, copy: bool = False) -> None:
        """Forget the named entry when it exists."""
        entry = self._entry(name, copy=copy)
        if self._folder is None:
            self._memory.pop(entry, None)
        else:
            await self._writer.commit(lambda files: files.remove(self._checked(*entry)))

    async def machine_id(self) -> str:
        """The stable identity used by a place plugin's SSH workers."""
        if self._folder is None:
            return ssh_identity(None)
        return await self._writer.commit(
            lambda files: ssh_identity(self._checked("machine-id").parent, files)
        )
