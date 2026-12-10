"""API models used by the kernel's own declarations."""

from pydantic import Field, JsonValue

from qoqpit.kernel.api.table import ApiModel
from qoqpit.kernel.change_records import KINDS
from qoqpit.kernel.harnesses import ChangeKind, Changes
from qoqpit.kernel.plugins import PluginInfo
from qoqpit.kernel.session_defaults import StartInfo
from qoqpit.kernel.settings import Device, SettingInfo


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
