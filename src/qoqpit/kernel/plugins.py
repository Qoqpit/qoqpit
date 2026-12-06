"""Plugins: folders with a manifest, found, loaded, enabled and disabled while running.

A plugin is a folder with `plugin.toml`. It contributes declaratively, by files the
kernel reads, and in code, by a Python module whose `setup(plugin)` registers methods,
topics and contributions through the `Plugin` it is given.
"""

import importlib.util
import inspect
import logging
import sys
import tomllib
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from types import CodeType, ModuleType
from typing import TYPE_CHECKING, Any, Literal

import anyio
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from qoqpit.kernel.agent_kinds import AGENT_KINDS
from qoqpit.kernel.api.table import API_VERSION, NAMESPACE, ApiModel, H, Topic
from qoqpit.kernel.harnesses import HARNESSES
from qoqpit.kernel.kinds import Kind
from qoqpit.kernel.model_sources import MODEL_SOURCES
from qoqpit.kernel.place_lifecycle import LIFECYCLE_PROVIDERS, ManagedPlace
from qoqpit.kernel.places import PLACES, PlaceState
from qoqpit.kernel.plugin_cleanup import close_callbacks
from qoqpit.kernel.screens import SCREENS, SITE
from qoqpit.kernel.settings import Setting

if TYPE_CHECKING:
    from qoqpit.kernel.core import Kernel

log = logging.getLogger(__name__)

MANIFEST = "plugin.toml"
BUILT_IN = Path(__file__).parents[1] / "plugins"
RESERVED = {"kernel", "rpc"}
ENABLED = "enabled"
KINDS: dict[str, Kind[Any]] = {
    kind.name: kind
    for kind in (AGENT_KINDS, PLACES, LIFECYCLE_PROVIDERS, HARNESSES, MODEL_SOURCES, SCREENS)
}

State = Literal["enabled", "disabled", "failed"]


def _relative(path: str) -> str:
    if Path(path).is_absolute() or ".." in Path(path).parts:
        raise ValueError(f"{path!r} is not inside the plugin folder")
    return path


class KindContribution(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    files: list[str] = Field(default_factory=list)
    """Patterns of files in the plugin folder, read as contributions of this kind."""
    entries: list[dict[str, Any]] = Field(default_factory=list)
    """Contributions of this kind written in the manifest itself."""

    @field_validator("files")
    @classmethod
    def _inside(cls, files: list[str]) -> list[str]:
        return [_relative(pattern) for pattern in files]


class Manifest(BaseModel):
    """`plugin.toml`."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(pattern=NAMESPACE.pattern)
    name: str = Field(min_length=1)
    version: str = Field(min_length=1)
    api: str
    description: str = ""
    module: str | None = None
    """A Python file in the plugin folder whose `setup(plugin)` is called."""
    contributes: dict[str, KindContribution] = Field(default_factory=dict)
    """What the plugin gives, by kind; a module may only give the kinds named here."""
    static: str | None = None
    """A folder in the plugin folder whose files the kernel serves at /plugins/<id>/."""
    sites: list[str] = Field(default_factory=list)
    """Outside sites the plugin's screens may load from; a plugin that names any starts
    disabled until the person enables it."""

    @field_validator("id")
    @classmethod
    def _not_reserved(cls, id: str) -> str:
        if id in RESERVED:
            raise ValueError(f"{id!r} is reserved")
        return id

    @field_validator("api")
    @classmethod
    def _served(cls, api: str) -> str:
        if api != API_VERSION:
            raise ValueError(f"written for API {api}; this kernel serves {API_VERSION}")
        return api

    @field_validator("contributes")
    @classmethod
    def _known_kinds(cls, contributes: dict[str, KindContribution]) -> dict[str, Any]:
        unknown = sorted(contributes.keys() - KINDS.keys())
        if unknown:
            raise ValueError(f"unknown kinds {unknown}; known: {sorted(KINDS)}")
        for name, contribution in contributes.items():
            if contribution.files and KINDS[name].from_file is None:
                raise ValueError(f"{name} are not given by files")
            if contribution.entries and KINDS[name].from_entry is None:
                raise ValueError(f"{name} are not written in the manifest")
        return contributes

    @field_validator("static")
    @classmethod
    def _static_inside(cls, static: str | None) -> str | None:
        return None if static is None else _relative(static)

    @field_validator("sites")
    @classmethod
    def _sites(cls, sites: list[str]) -> list[str]:
        for site in sites:
            if not SITE.fullmatch(site):
                raise ValueError(f"{site!r} is not https://host or https://host:port")
        return sites

    @field_validator("module")
    @classmethod
    def _inside(cls, module: str | None) -> str | None:
        return None if module is None else _relative(module)


class PluginInfo(ApiModel):
    id: str
    name: str
    version: str
    description: str
    folder: str
    built_in: bool
    state: State
    reason: str | None = None
    kinds: list[str] = Field(default_factory=list)
    """The kinds its manifest names, once the manifest was read."""
    sites: list[str] = Field(default_factory=list)
    """The outside sites its screens may load from."""
    contributes: dict[str, list[str]] = Field(default_factory=dict)
    """While enabled: the ids it gives, by kind."""
    methods: list[str] = Field(default_factory=list)
    """While enabled: its methods."""


def _reason(error: Exception) -> str:
    if isinstance(error, ValidationError):
        return "; ".join(
            f"{'.'.join(str(part) for part in issue['loc']) or 'manifest'}: {issue['msg']}"
            for issue in error.errors(include_url=False)
        )
    return str(error) or type(error).__name__


@dataclass
class Prepared:
    """What enabling a plugin needs from disk, read off the event loop."""

    manifest: Manifest
    files: dict[str, list[Any]]
    code: CodeType | None


def _within(folder: Path, path: Path) -> Path:
    """`path`, once it is certain that it leads to a file inside `folder`, links followed."""
    if not path.resolve().is_relative_to(folder.resolve()):
        raise ValueError(f"{path} leads outside the plugin folder")
    if not path.is_file():
        raise ValueError(f"{path} is not a file")
    return path


def _static(folder: Path, manifest: Manifest) -> Path | None:
    if manifest.static is None:
        return None
    path = folder / manifest.static
    if not path.resolve().is_relative_to(folder.resolve()) or not path.is_dir():
        raise ValueError(f"static: {path} is not a folder inside the plugin folder")
    return path


def _prepare(folder: Path) -> Prepared:
    file = folder / MANIFEST
    try:
        manifest = Manifest.model_validate(tomllib.loads(file.read_text(encoding="utf-8")))
    except (OSError, ValueError) as error:
        raise ValueError(f"{file}: {_reason(error)}") from None
    static = _static(folder, manifest)
    files: dict[str, list[Any]] = {}
    for name, contribution in manifest.contributes.items():
        kind = KINDS[name]
        read, entry = kind.from_file, kind.from_entry
        paths = sorted({path for pattern in contribution.files for path in folder.glob(pattern)})
        files[name] = [read(_within(folder, path)) for path in paths if read is not None]
        try:
            files[name] += [entry(item, static) for item in contribution.entries if entry]
        except ValueError as error:
            raise ValueError(f"{file}: contributes.{name}: {_reason(error)}") from None
    code = None
    if manifest.module is not None:
        path = _within(folder, folder / manifest.module)
        code = compile(path.read_text(encoding="utf-8"), str(path), "exec")
    return Prepared(manifest, files, code)


class Plugin:
    """What a plugin's `setup` is given: its own part of the kernel, and the public API."""

    def __init__(self, kernel: "Kernel", manifest: Manifest, folder: Path) -> None:
        self.id = manifest.id
        self.folder = folder
        self.data = None if kernel.data is None else kernel.data / "plugin-data" / manifest.id
        """The plugin's own folder of the data directory, made by the plugin when it needs
        it; None when the kernel keeps nothing on disk."""
        self._kernel = kernel
        self._manifest = manifest
        self._namespace = kernel.table.namespace(manifest.id)
        self.methods: list[str] = []
        self.topics: list[str] = []
        self.contributions: list[tuple[Kind[Any], str]] = []
        self.closers: list[Callable[[], Awaitable[None]]] = []

    def method(self, name: str, *, finish_on_disconnect: bool = False) -> Callable[[H], H]:
        def declare(handler: H) -> H:
            self._namespace.method(name, finish_on_disconnect=finish_on_disconnect)(handler)
            self.methods.append(f"{self.id}.{name}")
            return handler

        return declare

    def topic(self, name: str, payload: type[ApiModel], summary: str) -> Topic:
        topic = self._namespace.topic(name, payload, summary)
        self.topics.append(topic.name)
        return topic

    def publish(self, topic: str, payload: ApiModel) -> None:
        """Publish an event on this plugin's topic `<plugin id>.<topic>`."""
        self._kernel.events.publish(f"{self.id}.{topic}", payload)

    def contribute[T](self, kind: Kind[T], implementation: T) -> None:
        if kind.name not in self._manifest.contributes:
            raise ValueError(f"{self.id} does not name {kind.name} under contributes")
        id = self._kernel.contributions.add(kind, self.id, implementation)
        self.contributions.append((kind, id))

    async def call(self, method: str, params: dict[str, Any] | None = None) -> Any:
        return await self._kernel.call(method, params)

    def setting[T: (bool, int, float, str)](self, setting: Setting[T]) -> Setting[T]:
        """Declare `setting` as `<plugin id>.<name>`; clients reach it by `kernel.settings.*`."""
        if setting.name == ENABLED:
            raise ValueError(f"{self.id}.{ENABLED} is kept by the kernel")
        return self._kernel.settings.declare(self.id, setting)

    def value[T: (bool, int, float, str)](
        self, setting: Setting[T], device: str | None = None
    ) -> T:
        """A setting's current value, with its type; for a device setting, that device's."""
        return self._kernel.settings.value(setting, device)

    def watch[T: (bool, int, float, str)](
        self, setting: Setting[T], watcher: Callable[[T, str | None], None]
    ) -> Callable[[], None]:
        """Call `watcher` with the new value and the device on every change of the setting,
        until the result is called or the plugin is disabled."""
        return self._kernel.settings.watch(setting, watcher)

    async def withdraw(self) -> None:
        await self.close()
        for name in self.methods:
            self._kernel.table.methods.pop(name, None)
        for name in self.topics:
            self._kernel.table.topics.pop(name, None)
        for kind, id in self.contributions:
            self._kernel.contributions.remove(kind, id)
        self._kernel.settings.forget(self.id)
        self.methods, self.topics, self.contributions = [], [], []

    def on_close(self, callback: Callable[[], Awaitable[None]]) -> None:
        self.closers.append(callback)

    def place_changed(self, id: str, state: PlaceState) -> None:
        self._kernel.place_changed(id, state)

    def phase_changed(self, place: ManagedPlace) -> None:
        self._kernel.phase_changed(place)

    async def close(self) -> None:
        await close_callbacks(self.id, self.closers)


@dataclass
class Record:
    id: str
    folder: Path
    built_in: bool
    state: State = "disabled"
    reason: str | None = None
    manifest: Manifest | None = None
    plugin: Plugin | None = None
    module: ModuleType | None = field(default=None, repr=False)

    def info(self) -> PluginInfo:
        manifest, plugin = self.manifest, self.plugin
        contributes: dict[str, list[str]] = {}
        for kind, id in plugin.contributions if plugin else []:
            contributes.setdefault(kind.name, []).append(id)
        return PluginInfo(
            id=self.id,
            name=manifest.name if manifest else self.id,
            version=manifest.version if manifest else "",
            description=manifest.description if manifest else "",
            folder=str(self.folder),
            built_in=self.built_in,
            state=self.state,
            reason=self.reason,
            kinds=sorted(manifest.contributes) if manifest else [],
            sites=manifest.sites if manifest else [],
            contributes=contributes,
            methods=plugin.methods if plugin else [],
        )


class Plugins:
    """The plugins found in the built-in folder and the person's own folder."""

    def __init__(self, kernel: "Kernel", folders: Iterable[tuple[Path, bool]]) -> None:
        self._kernel = kernel
        self._folders = list(folders)
        self.records: dict[str, Record] = {}
        self._lock = anyio.Lock()
        self._started = False

    async def start(self) -> None:
        """Find every plugin and enable it; a plugin that fails is kept as failed."""
        found = await anyio.to_thread.run_sync(self._find)
        async with self._lock:
            for folder, built_in in found:
                record = Record(folder.name, folder, built_in)
                await self._enable(record, starting=True)
                if record.id in self.records:
                    record.id = str(folder)
                self.records[record.id] = record
            self._started = True

    def _find(self) -> list[tuple[Path, bool]]:
        return [
            (folder, built_in)
            for root, built_in in self._folders
            if root.is_dir()
            for folder in sorted(root.iterdir())
            if (folder / MANIFEST).is_file()
        ]

    def static(self, id: str) -> tuple[Path, list[str]] | None:
        """The folder of an enabled plugin's static files and its outside sites; None when
        the plugin is not enabled or has no static files. Reads the disk."""
        record = self.records.get(id)
        manifest = None if record is None or record.state != "enabled" else record.manifest
        if record is None or manifest is None or manifest.static is None:
            return None
        folder = record.folder / manifest.static
        if not folder.resolve().is_relative_to(record.folder.resolve()):
            return None
        return folder, manifest.sites

    def record(self, id: str) -> Record:
        record = self.records.get(id)
        if record is None:
            raise KeyError(id)
        return record

    async def enable(self, id: str) -> PluginInfo:
        async with self._lock:
            record = self.record(id)
            if record.state != "enabled":
                await self._enable(record)
                if record.id != id:
                    del self.records[id]
                    self.records[record.id] = record
                if record.manifest is not None:
                    enabled = self._enabled(record.manifest)
                    if enabled.default:
                        await self._kernel.settings.reset(enabled.key)
                    else:
                        await self._kernel.settings.write(enabled.key, value=True)
            return record.info()

    async def disable(self, id: str) -> PluginInfo:
        async with self._lock:
            record = self.record(id)
            if record.state == "enabled":
                await self._withdraw(record)
                record.state, record.reason = "disabled", None
                self._changed(record)
            if record.manifest is not None:
                key = self._enabled(record.manifest).key
                await self._kernel.settings.write(key, value=False)
            return record.info()

    def _enabled(self, manifest: Manifest) -> Setting[bool]:
        """The plugin's `enabled` setting, declared again after the plugin's own are dropped."""
        settings = self._kernel.settings
        declared = settings.declared.get(f"{manifest.id}.{ENABLED}")
        if declared is not None:
            return declared
        enabled = Setting(
            name=ENABLED,
            value_type=bool,
            default=not manifest.sites,
            label="Enabled",
            description=f"Whether {manifest.name} is enabled when the kernel starts. "
            "kernel.plugins.enable and kernel.plugins.disable change it and the plugin at once.",
            listed=False,
        )
        return settings.declare(manifest.id, enabled)

    def _refusal(self, record: Record, id: str) -> str | None:
        """Why the plugin in `record` cannot take the id `id`, if it cannot."""
        other = self.records.get(id)
        if other is not None and other is not record:
            return f"the id {id} is already used by {other.folder}"
        if record.manifest is not None and record.manifest.id != id:
            return f"the id changed from {record.manifest.id} to {id}; restart to take it"
        return None

    async def _enable(self, record: Record, *, starting: bool = False) -> None:
        try:
            prepared = await anyio.to_thread.run_sync(_prepare, record.folder)
        except Exception as error:  # noqa: BLE001 - a plugin that fails is listed as failed
            record.state, record.reason = "failed", _reason(error)
            log.warning("plugin %s failed: %s", record.folder, record.reason)
            self._changed(record)
            return
        id = prepared.manifest.id
        reason = self._refusal(record, id)
        if reason is not None:
            record.state, record.reason = "failed", reason
            self._changed(record)
            return
        record.manifest, record.id = prepared.manifest, id
        if starting and not self._kernel.settings.value(self._enabled(prepared.manifest)):
            record.state, record.reason = "disabled", None
            self._changed(record)
            return
        record.plugin = Plugin(self._kernel, prepared.manifest, record.folder)
        try:
            for name, implementations in prepared.files.items():
                for implementation in implementations:
                    record.plugin.contribute(KINDS[name], implementation)
            if prepared.code is not None:
                await self._run_module(record, prepared.code)
        except Exception as error:  # noqa: BLE001 - a plugin that fails is listed as failed
            await self._withdraw(record)
            record.state, record.reason = "failed", f"{record.folder}: {_reason(error)}"
            log.warning("plugin %s failed: %s", record.id, record.reason)
        else:
            record.state, record.reason = "enabled", None
        self._enabled(prepared.manifest)
        self._changed(record)

    async def _run_module(self, record: Record, code: CodeType) -> None:
        if record.plugin is None:
            raise RuntimeError(f"{record.folder} is not enabled")
        name = "qoqpit_plugin_" + record.plugin.id.replace("-", "_")
        spec = importlib.util.spec_from_loader(name, loader=None, origin=code.co_filename)
        if spec is None:
            raise ImportError(f"{code.co_filename} cannot be loaded")
        module = importlib.util.module_from_spec(spec)
        module.__file__ = code.co_filename
        sys.modules[name] = module
        record.module = module
        exec(code, module.__dict__)  # noqa: S102 - this is how a plugin's own module is run
        setup = getattr(module, "setup", None)
        if not callable(setup):
            raise TypeError(f"{code.co_filename} has no setup(plugin)")
        outcome = setup(record.plugin)
        if inspect.isawaitable(outcome):
            await outcome

    async def _withdraw(self, record: Record) -> None:
        if record.plugin is not None:
            await record.plugin.withdraw()
            record.plugin = None
        if record.module is not None:
            sys.modules.pop(record.module.__name__, None)
            record.module = None

    def _changed(self, record: Record) -> None:
        if self._started:
            self._kernel.events.publish("kernel.plugins.changed", record.info())
