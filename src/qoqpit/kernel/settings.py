"""Settings: each one declared once, kept in one store, read and written through the API."""

import logging
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from functools import partial
from pathlib import Path
from typing import Annotated, Any, Literal

import anyio
from pydantic import ConfigDict, Field, JsonValue, StringConstraints, TypeAdapter, ValidationError

from qoqpit.kernel.api.table import INVALID_PARAMS, NAMESPACE, SHORT_NAME, ApiModel, RpcError
from qoqpit.kernel.data import DataWriter, KeptFiles, keep_unreadable, read_json
from qoqpit.kernel.setting_lists import SettingList, SettingListInfo, list_info

log = logging.getLogger(__name__)

SETTINGS_FILE = "settings.json"
SECRETS_FILE = "secrets.json"
"""Both in the data directory; written whole, atomically, readable by the owner only."""

Scope = Literal["shared", "device"]
"""Shared: the person's choice everywhere. Device: one browser or app only."""

Device = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")]
"""The id a client sends for its device settings."""

TYPES: dict[type, str] = {bool: "boolean", int: "integer", float: "number", str: "string"}
STRICT = ConfigDict(strict=True)
ADAPTERS: dict[type, TypeAdapter[Any]] = {kind: TypeAdapter(kind, config=STRICT) for kind in TYPES}


class SettingInfo(ApiModel):
    """A setting as a client sees it: enough to draw a control for it."""

    key: str
    owner: str
    type: str
    """boolean, integer, number or string."""
    label: str
    description: str
    scope: str
    secret: bool
    choices: list[JsonValue] | None
    choice_labels: list[str] | None
    """What a list shows for each of the choices, in their order; null shows the values."""
    minimum: JsonValue
    maximum: JsonValue
    """A number's range, each end null when open."""
    order: int
    """Its place on its owner's page: the smaller first, then in the order declared."""
    section: str
    """The title of the section of its owner's page it is drawn in; empty for the
    untitled first section."""
    items: SettingListInfo | None
    """For a string that holds a JSON list: its items and their fields, which a client
    edits as rows; null otherwise."""
    listed: bool
    """Whether the settings page draws it; false for one with a screen of its own."""
    offered: str | None
    """For a string chosen from what is found at the time, such as the images installed: the
    method that lists them (`OfferedValues`), by its full name; null otherwise. With `items`
    of strings, the values are ticked, each found value once."""
    typed: bool
    """Whether an offered setting may also be typed by hand, under Advanced."""
    advanced: bool
    """Whether it is drawn folded under its page's Advanced."""
    checker: str | None
    """The method that checks it now (`CheckResult`), by its full name, behind a button
    named `checker_label`; null for none."""
    checker_label: str
    default: JsonValue
    value: JsonValue
    """The current value; null for a secret."""
    is_set: bool
    """Whether a value is stored, rather than the default."""


class OfferedValue(ApiModel):
    value: str
    label: str
    """What the list shows for it; the value itself where nothing more is known."""
    mark: str | None = Field(default=None, exclude_if=lambda value: value is None)
    """The address of its drawn mark, such as a harness's logo; null for none."""


class CheckResult(ApiModel):
    """What a setting's check (`Setting.checker`) found, in plain words."""

    ok: bool
    text: str


class OfferedValues(ApiModel):
    """What an offered setting (`Setting.offered`) is chosen from, as found now."""

    values: list[OfferedValue]
    reason: str | None = None
    """Why nothing could be found, in plain words; null when the values were read."""
    unfinished: bool = False
    """Whether nothing was looked for since a setting it needs is not filled in yet, which
    `reason` then names: what is still needed, not a failure."""


class SettingChanged(ApiModel):
    key: str
    device: str | None
    """The device whose setting changed; null for a shared setting."""
    value: JsonValue
    """The new value; null for a secret."""
    is_set: bool


@dataclass(frozen=True, kw_only=True)
class Setting[T: (bool, int, float, str)]:
    """A setting's description. `Settings.declare` gives it its owner and returns it;
    `Settings.value` reads it with its type."""

    name: str
    value_type: type[T]
    default: T
    label: str
    description: str
    scope: Scope = "shared"
    secret: bool = False
    """A secret is a shared string whose value no client ever reads back."""
    choices: tuple[T, ...] | None = None
    choice_labels: tuple[str, ...] | None = None
    """What a list shows for each of the choices, in their order."""
    minimum: T | None = None
    maximum: T | None = None
    """The range of an integer or a number."""
    order: int = 0
    """Its place on its owner's settings page: the smaller first, then in the order declared."""
    section: str = ""
    """The title of the section of its owner's page it is drawn in, the sections in the order
    of their first setting; empty for the untitled first section."""
    items: SettingList | None = None
    """For a string that holds a JSON list: its items and their fields, edited as rows."""
    listed: bool = True
    """Whether the settings page draws it; false for one with a screen of its own, such as a
    plugin's `enabled`, which the plugin screen switches."""
    offered: str = ""
    """For a string chosen from what is found at the time: the name of its owner's method
    that lists the values (`OfferedValues`), such as `images`; empty for none. With `items`
    of strings, the values found are ticked."""
    typed: bool = False
    """Whether an offered setting may also be typed by hand, folded under Advanced: a text
    field, or with `items` its rows."""
    advanced: bool = False
    """Whether it is drawn folded under its page's Advanced, for what few people change."""
    checker: str = ""
    """The name of its owner's method that checks it now and says so (`CheckResult`), such
    as `check`, behind a button named `checker_label`; empty for none."""
    checker_label: str = "Check"
    valid: Callable[[T], str | None] | None = None
    """Why a value of the right type does not fit, or None when it does."""
    owner: str = ""
    """The kernel or a plugin's id; set by `Settings.declare`."""

    @property
    def key(self) -> str:
        return f"{self.owner}.{self.name}"

    def check(self, value: Any) -> T:
        """`value` as this setting's type, or `RpcError` with the reason it does not fit."""
        try:
            checked: T = ADAPTERS[self.value_type].validate_python(value)
        except ValidationError as invalid:
            raise self._refused(invalid.errors()[0]["msg"]) from None
        if self.choices is not None and checked not in self.choices:
            raise self._refused("Input should be one of " + ", ".join(map(repr, self.choices)))
        if self.minimum is not None and checked < self.minimum:
            raise self._refused(f"Input should be at least {self.minimum}")
        if self.maximum is not None and checked > self.maximum:
            raise self._refused(f"Input should be at most {self.maximum}")
        reason = None if self.valid is None else self.valid(checked)
        if reason is not None:
            raise self._refused(reason)
        return checked

    def _refused(self, reason: str) -> RpcError:
        return RpcError(INVALID_PARAMS, "Invalid value", {"key": self.key, "reason": reason})


Watcher = Callable[[Any, str | None], None]


@dataclass
class Stored:
    shared: dict[str, Any] = field(default_factory=dict)
    devices: dict[str, dict[str, Any]] = field(default_factory=dict)
    secrets: dict[str, str] = field(default_factory=dict)

    def find(self, setting: Setting[Any], device: str | None) -> Any:
        if setting.secret:
            return self.secrets.get(setting.key)
        if setting.scope == "device":
            return None if device is None else self.devices.get(device, {}).get(setting.key)
        return self.shared.get(setting.key)

    def changed(self, setting: Setting[Any], value: Any, device: str | None) -> "Stored":
        """A copy with the setting's value, or without it when `value` is None."""
        stored = Stored(dict(self.shared), dict(self.devices), dict(self.secrets))
        values: dict[str, Any] = stored.shared
        if setting.secret:
            values = stored.secrets
        elif device is not None:
            values = stored.devices[device] = dict(self.devices.get(device, {}))
        if value is None:
            values.pop(setting.key, None)
        else:
            values[setting.key] = value
        if device is not None and not values:
            del stored.devices[device]
        return stored


class Settings:
    """The store: values in `settings.json`, secrets in `secrets.json`, or only in memory
    when there is no data directory.

    The files are read once, when the store is made; every change writes the whole file
    anew under one lock, then tells the watchers and `publish`.
    """

    def __init__(
        self,
        data: Path | None = None,
        publish: Callable[[SettingChanged], object] | None = None,
        *,
        writer: DataWriter | None = None,
    ) -> None:
        self.data = data
        self.publish = publish
        self.writer = writer or DataWriter()
        self.declared: dict[str, Setting[Any]] = {}
        self._watchers: dict[str, list[Watcher]] = {}
        self._lock = anyio.Lock()
        self._stored = Stored() if data is None else _load(data)

    def declare[T: (bool, int, float, str)](self, owner: str, setting: Setting[T]) -> Setting[T]:
        """Declare `setting` as `<owner>.<name>`, where the owner is `kernel` or a plugin's id."""
        declared = replace(setting, owner=owner)
        key = declared.key
        if not NAMESPACE.fullmatch(owner) or not SHORT_NAME.fullmatch(setting.name):
            raise ValueError(f"not a setting key: {key!r}")
        if key in self.declared:
            raise ValueError(f"{key} is declared twice")
        problem = _declaration_problem(declared)
        if problem is not None:
            raise TypeError(f"{key}: {problem}")
        self.declared[key] = declared
        return declared

    def value[T: (bool, int, float, str)](
        self, setting: Setting[T], device: str | None = None
    ) -> T:
        """The setting's current value; for a device setting, that device's."""
        stored = self._stored.find(setting, device)
        if stored is None:
            return setting.default
        try:
            return setting.check(stored)
        except RpcError:
            return setting.default

    def watch[T: (bool, int, float, str)](
        self, setting: Setting[T], watcher: Callable[[T, str | None], None]
    ) -> Callable[[], None]:
        """Call `watcher` with the new value and the device (None when shared) on every
        change; the result stops it."""
        watchers = self._watchers.setdefault(setting.key, [])
        watchers.append(watcher)
        return lambda: watchers.remove(watcher)

    def forget(self, owner: str) -> None:
        """Drop the owner's declarations and watchers, as when a plugin is disabled; its
        stored values stay for when it is declared again."""
        for key in [key for key, setting in self.declared.items() if setting.owner == owner]:
            del self.declared[key]
            self._watchers.pop(key, None)

    def drop(self, *keys: str) -> None:
        """Forget the stored values of settings no longer declared, such as one a release
        retired; the next write leaves them out of the file."""
        stored = self._stored
        shared = {key: value for key, value in stored.shared.items() if key not in keys}
        devices = {
            device: kept
            for device, values in stored.devices.items()
            if (kept := {key: value for key, value in values.items() if key not in keys})
        }
        self._stored = Stored(shared, devices, dict(stored.secrets))

    def setting(self, key: str) -> Setting[Any]:
        setting = self.declared.get(key)
        if setting is None:
            raise RpcError(INVALID_PARAMS, "Unknown setting", {"key": key})
        return setting

    def info(self, setting: Setting[Any], device: str | None = None) -> SettingInfo:
        return SettingInfo(
            key=setting.key,
            owner=setting.owner,
            type=TYPES[setting.value_type],
            label=setting.label,
            description=setting.description,
            scope=setting.scope,
            secret=setting.secret,
            choices=None if setting.choices is None else list(setting.choices),
            choice_labels=None if setting.choice_labels is None else list(setting.choice_labels),
            minimum=setting.minimum,
            maximum=setting.maximum,
            order=setting.order,
            section=setting.section,
            items=list_info(setting.items),
            listed=setting.listed,
            offered=f"{setting.owner}.{setting.offered}" if setting.offered else None,
            typed=setting.typed,
            advanced=setting.advanced,
            checker=f"{setting.owner}.{setting.checker}" if setting.checker else None,
            checker_label=setting.checker_label,
            default=None if setting.secret else setting.default,
            value=None if setting.secret else self.value(setting, device),
            is_set=self._stored.find(setting, device) is not None,
        )

    async def write(self, key: str, value: Any, device: str | None = None) -> SettingInfo:
        """Store a value; one that does not fit the setting's type is refused."""
        setting = self.setting(key)
        return await self._change(setting, setting.check(value), device)

    async def reset(self, key: str, device: str | None = None) -> SettingInfo:
        """Forget the stored value, so that the default applies."""
        return await self._change(self.setting(key), None, device)

    async def _change(self, setting: Setting[Any], value: Any, device: str | None) -> SettingInfo:
        if setting.scope != "device":
            device = None
        elif device is None:
            raise RpcError(INVALID_PARAMS, "A device setting needs a device", {"key": setting.key})
        save = _save_secrets if setting.secret else _save_settings
        async with self._lock:
            stored = self._stored.changed(setting, value, device)

            def accept(_: None) -> None:
                self._stored = stored

            if self.data is None:
                accept(None)
            else:
                await self.writer.commit(partial(save, self.data, stored), accept=accept)
        self._tell(setting, device)
        info = self.info(setting, device)
        if self.publish is not None:
            change = SettingChanged(
                key=setting.key, device=device, value=info.value, is_set=info.is_set
            )
            self.publish(change)
        return info

    def _tell(self, setting: Setting[Any], device: str | None) -> None:
        current = self.value(setting, device)
        for watcher in list(self._watchers.get(setting.key, [])):
            try:
                watcher(current, device)
            except Exception as error:
                if setting.secret:
                    failure = type(error).__name__
                    log.error("a watcher of %s failed: %s", setting.key, failure)  # noqa: TRY400 - a traceback could hold the secret
                else:
                    log.exception("a watcher of %s failed", setting.key)


def _declaration_problem(setting: Setting[Any]) -> str | None:
    problem = _shape_problem(setting)
    if problem is not None:
        return problem
    try:
        setting.check(setting.default)
    except RpcError as error:
        return f"the default does not fit: {error.data['reason']}"
    return None


def _shape_problem(setting: Setting[Any]) -> str | None:
    if setting.value_type not in TYPES:
        return "a setting is a boolean, integer, number or string"
    if setting.secret and (
        setting.value_type is not str or setting.scope != "shared" or setting.choices
    ):
        return "a secret is a shared string without choices"
    if setting.choice_labels is not None and (
        setting.choices is None or len(setting.choice_labels) != len(setting.choices)
    ):
        return "choice labels name each of the choices"
    if (setting.minimum is not None or setting.maximum is not None) and (
        setting.value_type not in (int, float)
    ):
        return "only an integer or a number has a range"
    return _drawn_problem(setting)


def _drawn_problem(setting: Setting[Any]) -> str | None:
    """Why the setting's list of offered values or its rows cannot be drawn, if they cannot."""
    ticked = setting.items is not None and setting.items.shape == "strings"
    if setting.offered and (
        setting.value_type is not str
        or setting.secret
        or setting.choices
        or (setting.items and not ticked)
    ):
        return "only a string that is not a secret, a choice or a list of objects is offered"
    if setting.typed and not setting.offered:
        return "only an offered setting is also typed"
    if setting.items is not None:
        return _list_problem(setting, setting.items)
    return None


def _list_problem(setting: Setting[Any], items: SettingList) -> str | None:
    if setting.value_type is not str or setting.secret or setting.choices:
        return "only a string that is not a secret and has no choices holds a list"
    return items.problem()


def _load(data: Path) -> Stored:
    settings, secrets = read_json(data / SETTINGS_FILE), read_json(data / SECRETS_FILE)
    shared, devices = settings.get("shared", {}), settings.get("devices", {})
    shared = shared if isinstance(shared, dict) else {}
    devices = (
        {name: values for name, values in devices.items() if isinstance(values, dict)}
        if isinstance(devices, dict)
        else {}
    )
    secrets = {key: value for key, value in secrets.items() if isinstance(value, str)}
    return Stored(shared, devices, secrets)


def _save_settings(data: Path, stored: Stored, files: KeptFiles) -> None:
    path = data / SETTINGS_FILE
    content = read_json(path)
    devices = content.get("devices", {})
    unreadable = (
        {name: value for name, value in devices.items() if not isinstance(value, dict)}
        if isinstance(devices, dict)
        else {}
    )
    if (
        not isinstance(devices, dict)
        or not isinstance(content.get("shared", {}), dict)
        or not unreadable.keys().isdisjoint(stored.devices)
    ):
        keep_unreadable(path, move=False)
    updated = {"shared": stored.shared, "devices": {**unreadable, **stored.devices}}
    files.json(path, {**content, **updated})


def _save_secrets(data: Path, stored: Stored, files: KeptFiles) -> None:
    path = data / SECRETS_FILE
    unreadable = {
        key: value for key, value in read_json(path).items() if not isinstance(value, str)
    }
    if not unreadable.keys().isdisjoint(stored.secrets):
        keep_unreadable(path, move=False)
    files.json(path, {**unreadable, **stored.secrets})
