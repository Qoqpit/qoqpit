"""The kernel: its method table, its events and its own methods."""

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager, suppress
from datetime import datetime
from importlib.metadata import version
from pathlib import Path
from typing import Any

import anyio
from pydantic import Field, JsonValue

from qoqpit.kernel.agent_kind_list import AgentKinds
from qoqpit.kernel.agent_kind_methods import declare as declare_agent_kinds
from qoqpit.kernel.api.events import EventHub
from qoqpit.kernel.api.rpc import answer
from qoqpit.kernel.api.schema import openrpc
from qoqpit.kernel.api.table import (
    API_VERSION,
    INVALID_PARAMS,
    NEEDS_WEBSOCKET,
    ApiModel,
    Caller,
    MethodTable,
    NoParams,
    RpcError,
)
from qoqpit.kernel.appearance import TEXT_SIZE, THEME
from qoqpit.kernel.change_records import KINDS
from qoqpit.kernel.chat_methods import declare as declare_chats
from qoqpit.kernel.chat_records import Kept
from qoqpit.kernel.chats import CHAT_CHANGED
from qoqpit.kernel.copy_destinations import CopySnapshot
from qoqpit.kernel.data import DataWriter
from qoqpit.kernel.data_copy import COPY_CHANGED, DataCopy
from qoqpit.kernel.data_copy import declare as declare_copies
from qoqpit.kernel.harness_context import Context, same_size, size_of
from qoqpit.kernel.harness_marks import mark_address
from qoqpit.kernel.harnesses import HARNESSES, ChangeKind, Changes
from qoqpit.kernel.kinds import Contributions
from qoqpit.kernel.message_methods import declare as declare_messages
from qoqpit.kernel.messages import Messages
from qoqpit.kernel.model_sources import MODEL_SOURCES, OwnLogin
from qoqpit.kernel.note_methods import declare as declare_notes
from qoqpit.kernel.notes import COMMAND as NOTE_COMMAND
from qoqpit.kernel.notes import Notes
from qoqpit.kernel.pages import Pages
from qoqpit.kernel.place_lifecycle import ManagedPlace
from qoqpit.kernel.place_methods import PHASE_CHANGED, phase_changed, phase_of
from qoqpit.kernel.place_methods import declare as declare_places
from qoqpit.kernel.places import PlaceState
from qoqpit.kernel.plain_terminals import PlainTerminals
from qoqpit.kernel.plugin_cleanup import close_callbacks
from qoqpit.kernel.plugins import BUILT_IN, PluginInfo, Plugins
from qoqpit.kernel.prices import PriceSource
from qoqpit.kernel.question_methods import declare as declare_answers
from qoqpit.kernel.screens import declare as declare_screens
from qoqpit.kernel.session_changes import SessionChanges
from qoqpit.kernel.session_changes import declare as declare_changes
from qoqpit.kernel.session_defaults import StartInfo, start_info
from qoqpit.kernel.session_defaults import declare as declare_defaults
from qoqpit.kernel.session_kinds import SessionKinds
from qoqpit.kernel.session_methods import declare as declare_sessions
from qoqpit.kernel.session_records import now
from qoqpit.kernel.session_sleep import Sleeps
from qoqpit.kernel.session_sources import SessionSources
from qoqpit.kernel.session_sources import declare as declare_sources
from qoqpit.kernel.sessions import CHANGED as SESSIONS_CHANGED
from qoqpit.kernel.sessions import REMOVED as SESSION_REMOVED
from qoqpit.kernel.sessions import Sessions
from qoqpit.kernel.settings import Device, SettingChanged, SettingInfo, Settings
from qoqpit.kernel.terminals import CHANGED, RESIZED, Terminals
from qoqpit.kernel.usage import UsageBook
from qoqpit.kernel.usage_methods import declare as declare_usage
from qoqpit.kernel.usage_methods import prices
from qoqpit.kernel.voice import BRIEF_ANSWERS, LISTENING, RATE, READ_NEW, VOICE, VOICES
from qoqpit.kernel.wakes import Wakes

NAME = "qoqpit"
SETTINGS_CHANGED = "kernel.settings.changed"


class KernelInfo(ApiModel):
    name: str
    version: str
    api_version: str


class Subscribe(ApiModel):
    topics: list[str]
    after: int | None = Field(default=None, ge=0)
    run: str | None = None
    """The kernel run `after` counts in, as an earlier subscription gave it."""
    device: Device | None = None


class Subscription(ApiModel):
    sequence: int
    reload: bool
    run: str
    """This run of the kernel; sequence numbers count anew when the kernel starts again."""


class Unsubscribe(ApiModel):
    topics: list[str] | None = None


class Ping(ApiModel):
    message: str = "ping"


class Pinged(ApiModel):
    sequence: int


class PluginId(ApiModel):
    id: str


class PluginList(ApiModel):
    plugins: list[PluginInfo]


class SettingsQuery(ApiModel):
    device: Device | None = None


class SettingList(ApiModel):
    settings: list[SettingInfo]


class SettingKey(ApiModel):
    key: str
    device: Device | None = None


class SettingWrite(ApiModel):
    key: str
    value: JsonValue
    device: Device | None = None


class ModelInfo(ApiModel):
    id: str
    name: str


class CapabilitiesInfo(ApiModel):
    terminal: bool
    resume: bool
    reports_state: bool
    models: list[ModelInfo]
    login_transfer: bool = False
    stop_waiting_for_permission: bool = Field(default=False, exclude_if=lambda value: not value)
    workspace_trust_on_start: bool = Field(default=False, exclude_if=lambda value: not value)
    reads_models: bool = Field(default=False, exclude_if=lambda value: not value)
    """Its own login's models are read on each computer and account, and listed by
    `kernel.modelSources.list` rather than in `models`."""
    changes: list[ChangeKind] = Field(default_factory=list, exclude_if=lambda value: not value)
    """What its running sessions can change for themselves (`kernel.sessions.change`)."""
    start: StartInfo | None = Field(default=None, exclude_if=lambda value: value is None)
    """What a new session can start with besides its model (`kernel.sessions.create`)."""


def changed(changes: Changes | None) -> list[ChangeKind]:
    return [] if changes is None else [kind for kind in KINDS if kind in changes.kinds]


class HarnessInfo(ApiModel):
    id: str
    name: str
    plugin: str
    capabilities: CapabilitiesInfo
    mark: str | None = Field(default=None, exclude_if=lambda value: value is None)
    """Where the kernel serves the mark its plugin gives; absent for the letters of its name."""


class HarnessList(ApiModel):
    harnesses: list[HarnessInfo]


class Kernel:
    """The kernel, with the built-in plugins and, given its data directory, the person's."""

    def __init__(
        self, data: Path | None = None, *, data_changed: Callable[[Path], None] | None = None
    ) -> None:
        self.data = data
        """The data directory; None keeps nothing on disk."""
        self.data_writer = DataWriter(data_changed)
        self.table = MethodTable()
        self.events = EventHub(self.table)
        self.settings = Settings(
            data,
            lambda change: self.events.publish(SETTINGS_CHANGED, change, change.device),
            writer=self.data_writer,
        )
        self.info = KernelInfo(name=NAME, version=version(NAME), api_version=API_VERSION)
        self.contributions = Contributions()
        self.copies = DataCopy(data, self.contributions, self.data_writer)
        self.copies.publish = lambda: self.events.publish(COPY_CHANGED, NoParams())
        self.agent_kinds = AgentKinds(data, self.contributions, self.events.publish)
        self.contributions.add(MODEL_SOURCES, "kernel", OwnLogin())
        self.sources = SessionSources(self.contributions, self.settings)
        self.usage = UsageBook(
            data,
            prices(self.settings),
            self.events.publish,
            self._source_prices,
            self._answered,
            writer=self.data_writer,
            measured=self._measured,
        )
        kinds = SessionKinds(data, self.agent_kinds, self.data_writer)
        self.terminals = Terminals(
            self.contributions,
            lambda change: self.events.publish(CHANGED, change),
            lambda size: self.events.publish(RESIZED, size),
        )
        self.sessions = Sessions(
            data,
            self.contributions,
            self.events.publish,
            kinds,
            self.usage.counting,
            self.sources,
            self.terminals,
            self.data_writer,
        )
        self.copies.capture_native = self._copy_native
        self.messages = Messages(
            data, self.sessions, self.events.publish, self.settings, self.data_writer
        )
        self.changes = SessionChanges(self.sessions, self.events.publish, made=self.usage.again)
        self.sleeps = Sleeps(self.sessions, self.messages, self.changes, self.events.listen)
        self.wakes = Wakes(self.sessions, self.messages, self.events.listen)
        self.pages = Pages(self.events)
        self.plain_terminals = PlainTerminals(
            data, self.sessions, self.events.publish, self.data_writer
        )
        self.sessions.chats.waiting_before = self._waiting_before
        self.events.listen(SESSIONS_CHANGED, self.messages.session_changed)
        self.events.listen(SESSION_REMOVED, self.messages.session_removed)
        self.events.listen(CHAT_CHANGED, self.messages.chat_changed)
        self.messages.commands[NOTE_COMMAND] = "note_command.py"
        self.notes = Notes(
            data, self.sessions, self.messages, self.events.publish, self.data_writer
        )
        kinds.prepare_commands = self.notes.prepare_commands
        folders = [(BUILT_IN, True)] + ([(data / "plugins", False)] if data is not None else [])
        self.plugins = Plugins(self, folders)
        self._started = False
        self._declare()

    def _waiting_before(self, id: str, at: datetime, kept: Kept) -> bool:
        return self.changes.waiting_before(id, at, kept) or self.messages.waiting_before(
            id, at, kept
        )

    async def _copy_native(self, snapshot: CopySnapshot) -> CopySnapshot:
        return await self.sources.histories.capture(self.sessions.records.values(), snapshot)

    async def _answered(self, id: str, model: str, effort: str | None) -> None:
        replies = self.usage.replies.get(id, {}).values()
        newest = max((reply.at for reply in replies if not reply.is_subagent), default=None)
        if newest is None or not self.changes.outdated(id, newest):
            await self.sessions.answered(id, model, effort)

    async def _measured(self, id: str, context: Context) -> None:
        record = self.sessions.records.get(id)
        size = size_of(context, now())
        if record is None or record.ended is not None or same_size(record.context, size):
            return
        with suppress(RpcError):
            await self.sessions.update(id, context=size)
        self.sessions.changed(id)

    def _source_prices(self, session: str) -> PriceSource | None:
        """The prices of the model source the session uses."""
        record = self.sessions.records.get(session)
        return None if record is None else self.sources.prices(record.source, record.harness)

    async def start(self) -> None:
        """Load the plugins; done once, before the kernel takes requests."""
        if not self._started:
            self._started = True
            await self.plugins.start()

    @asynccontextmanager
    async def running(self) -> AsyncIterator[None]:
        """Start, then keep the kernel's sessions open and follow the person's kinds of
        agents until the context ends; the sessions' agents keep running after it, and are
        found again when the kernel next runs."""
        await self.start()
        await self.usage.load()
        await self.messages.load()
        await self.notes.load()
        async with (
            self._plugin_lifetime(),
            self.copies.running(),
            self.sessions.running(),
            self.messages.running(),
            self.changes.running(),
            self.usage.running(self.sessions),
            self.plugins.jobs.running(),
            anyio.create_task_group() as tasks,
        ):
            tasks.start_soon(self.agent_kinds.watch)
            try:
                yield
            finally:
                tasks.cancel_scope.cancel()

    @asynccontextmanager
    async def _plugin_lifetime(self) -> AsyncIterator[None]:
        try:
            yield
        finally:
            for record in list(self.plugins.records.values()):
                if record.plugin is not None:
                    await close_callbacks(record.id, [record.plugin.close])

    def place_changed(self, id: str, state: PlaceState) -> None:
        self.sessions.sources.place_states[id] = state, now()
        self.sessions.resumes.forget(id)
        for record in self.sessions.records.values():
            if record.place == id and record.ended is None:
                self.events.publish(SESSIONS_CHANGED, self.sessions.info(record.id))

    def phase_changed(self, place: ManagedPlace) -> None:
        self.events.publish(PHASE_CHANGED, phase_of(place))
        phase_changed(self.sessions, place)

    async def call(self, method: str, params: dict[str, Any] | None = None) -> Any:
        """Call a method in-process, as a client would; raise `RpcError` on an error."""
        request = {"jsonrpc": "2.0", "id": 0, "method": method, "params": params or {}}
        response = await answer(self.table, request, Caller())
        if "error" in response:
            error = response["error"]
            raise RpcError(error["code"], error["message"], error.get("data"))
        return response["result"]

    def _declare(self) -> None:
        self._declare_own()
        self._declare_plugins()
        self._declare_settings()
        declare_copies(self.table.namespace("kernel"), self.copies)
        declare_agent_kinds(self.table.namespace("kernel"), self.agent_kinds)
        self._declare_harnesses()
        declare_places(
            self.table.namespace("kernel"),
            self.contributions,
            self.sessions,
            lambda: self._started,
        )
        self.terminals.declare(self.table.namespace("kernel"))
        declare_sessions(
            self.table.namespace("kernel"), self.sessions, self.usage, self.plain_terminals
        )
        declare_changes(self.table.namespace("kernel"), self.changes)
        declare_usage(
            self.table.namespace("kernel"), self.sessions, self.usage, self.settings, self.sources
        )
        declare_chats(self.table.namespace("kernel"), self.sessions, self.sleeps)
        declare_answers(self.table.namespace("kernel"), self.sessions, self.events, self.settings)
        declare_messages(self.table.namespace("kernel"), self.messages, self.wakes, self.sleeps)
        declare_notes(self.table.namespace("kernel"), self.notes, self.pages)
        declare_sources(self.table.namespace("kernel"), self.sources)
        declare_defaults(self.table.namespace("kernel"), self.sources)
        declare_screens(self.table.namespace("kernel"), self.contributions)

    def _declare_own(self) -> None:
        kernel, rpc = self.table.namespace("kernel"), self.table.namespace("rpc")
        kernel.topic("ping", Ping, "Published by kernel.ping; for testing clients.")

        @kernel.method("info")
        async def info(_params: NoParams) -> KernelInfo:
            """The kernel's name and version, and the API version."""
            return self.info

        @rpc.method("discover")
        async def discover(_params: NoParams) -> dict[str, Any]:
            """The OpenRPC description of every method and event topic."""
            return openrpc(self.table)

        @kernel.method("subscribe")
        async def subscribe(params: Subscribe, caller: Caller) -> Subscription:
            """Receive events of the topics as kernel.event notifications (WebSocket only).

            With `after`, the kept events after that sequence number come first; when
            they are no longer kept, `reload` is true and nothing is replayed. Sequence
            numbers count anew when the kernel starts again: with `run`, the run `after`
            counts in, a client that was subscribed to an earlier run is told to reload
            rather than given events of this one as if they followed. With `device`,
            the client also receives the events meant for that device only, such as a change
            of its device settings; without it, only the events meant for everyone.
            """
            if caller.connection is None:
                raise RpcError(NEEDS_WEBSOCKET, "Events need the WebSocket")
            reload = self.events.subscribe(
                caller.connection, params.topics, params.after, params.device, params.run
            )
            return Subscription(sequence=self.events.sequence, reload=reload, run=self.events.run)

        @kernel.method("unsubscribe")
        async def unsubscribe(params: Unsubscribe, caller: Caller) -> None:
            """Stop receiving events of the topics, or of all topics."""
            if caller.connection is not None:
                self.events.unsubscribe(caller.connection, params.topics)

        @kernel.method("ping")
        async def ping(params: Ping) -> Pinged:
            """Publish a kernel.ping event."""
            return Pinged(sequence=self.events.publish("kernel.ping", params).sequence)

    def _declare_plugins(self) -> None:
        kernel = self.table.namespace("kernel")
        kernel.topic("plugins.changed", PluginInfo, "A plugin was enabled, disabled or failed.")

        def known_plugin(id: str) -> None:
            if id not in self.plugins.records:
                raise RpcError(INVALID_PARAMS, "Unknown plugin", {"id": id})

        @kernel.method("plugins.list")
        async def list_plugins(_params: NoParams) -> PluginList:
            """Every plugin found, enabled, disabled or failed and why."""
            return PluginList(plugins=[record.info() for record in self.plugins.records.values()])

        @kernel.method("plugins.enable", finish_on_disconnect=True)
        async def enable_plugin(params: PluginId) -> PluginInfo:
            """Enable a plugin, reading it from its folder again."""
            known_plugin(params.id)
            return await self.plugins.enable(params.id)

        @kernel.method("plugins.disable", finish_on_disconnect=True)
        async def disable_plugin(params: PluginId) -> PluginInfo:
            """Disable a plugin, withdrawing its contributions and methods."""
            known_plugin(params.id)
            return await self.plugins.disable(params.id)

    def _declare_settings(self) -> None:
        kernel = self.table.namespace("kernel")
        self.settings.declare("kernel", THEME)
        self.settings.declare("kernel", TEXT_SIZE)
        for flag in (VOICE, READ_NEW):
            self.settings.declare("kernel", flag)
        self.settings.declare("kernel", RATE)
        self.settings.declare("kernel", BRIEF_ANSWERS)
        self.settings.declare("kernel", LISTENING)
        self.settings.declare("kernel", VOICES)

        kernel.topic(
            "settings.changed",
            SettingChanged,
            "Published on every change of a setting, with its key and new value; a secret's "
            "value is never sent. A device setting's change reaches only the subscribers "
            "of that device.",
        )

        @kernel.method("settings.list")
        async def list_settings(params: SettingsQuery) -> SettingList:
            """Every declared setting with its description and current value.

            Device settings have the device's value, or their default without a device.
            """
            declared = self.settings.declared.values()
            return SettingList(settings=[self.settings.info(s, params.device) for s in declared])

        @kernel.method("settings.get")
        async def get_setting(params: SettingKey) -> SettingInfo:
            """One setting with its description and current value."""
            return self.settings.info(self.settings.setting(params.key), params.device)

        @kernel.method("settings.set", finish_on_disconnect=True)
        async def set_setting(params: SettingWrite) -> SettingInfo:
            """Store a setting's value; a value that does not fit its type is refused.

            A device setting needs the device.
            """
            return await self.settings.write(params.key, params.value, params.device)

        @kernel.method("settings.reset", finish_on_disconnect=True)
        async def reset_setting(params: SettingKey) -> SettingInfo:
            """Return a setting to its default."""
            return await self.settings.reset(params.key, params.device)

    def _declare_harnesses(self) -> None:
        kernel = self.table.namespace("kernel")

        @kernel.method("harnesses.list")
        async def list_harnesses(_params: NoParams) -> HarnessList:
            """The harnesses the enabled plugins give, with what each can do."""
            harnesses = []
            for id, contribution in sorted(self.contributions.of(HARNESSES).items()):
                capabilities = contribution.implementation.capabilities
                models = [ModelInfo(id=model.id, name=model.name) for model in capabilities.models]
                harnesses.append(
                    HarnessInfo(
                        id=id,
                        name=contribution.implementation.name,
                        plugin=contribution.plugin,
                        capabilities=CapabilitiesInfo(
                            terminal=capabilities.terminal,
                            resume=capabilities.resume,
                            reports_state=capabilities.reports_state,
                            models=models,
                            login_transfer=capabilities.login is not None
                            and capabilities.login.transfer is not None,
                            stop_waiting_for_permission=capabilities.stop_waiting_for_permission,
                            workspace_trust_on_start=capabilities.workspace_trust_on_start,
                            reads_models=capabilities.model_reader is not None,
                            changes=changed(capabilities.changes),
                            start=start_info(capabilities.start),
                        ),
                        mark=mark_address(contribution, self.plugins.static),
                    )
                )
            return HarnessList(harnesses=harnesses)
