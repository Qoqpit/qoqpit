"""A model source: an endpoint, a vendor's API or a company gateway, at an address and
with a key. Its kind (`kinds.py`) fills in what it implies: the address where it is fixed
and the variables each harness's program reads the address and the key from, which the
settings under Advanced may name instead, listing the kind's own first. The harnesses and
the models are ticked from what can use the kind and what the endpoint lists; the key is
a secret.

Its check validates the settings. For a local launch it also asks the address for
an answer without the key, since the harness will reach it from the same computer.
Remote launches depend on the place's private launch environment and the harness's
own connection to the endpoint. Test connection reads the endpoint's list of models with
the key and says in plain words what failed.
"""

import json
import re
import urllib.error
import urllib.request
from collections.abc import Mapping, Sequence
from contextlib import suppress
from typing import Any
from urllib.parse import urlsplit

import anyio.to_thread

from qoqpit.plugin_api import (
    CheckResult,
    Endpoint,
    Harness,
    ItemField,
    Model,
    Plugin,
    Rates,
    Setting,
    SettingList,
    SetupButton,
    SetupLine,
    SourceCheck,
    SourceLaunch,
)

from .kinds import KINDS, Kind, ListingError, Variables, read_models

LOCAL = "local"
TIMEOUT = 3.0
"""Seconds the endpoint has to answer the check."""
SERVER_ERROR = 500
VARIABLE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")

KIND = Setting(
    name="kind",
    value_type=str,
    default="",
    label="Kind of endpoint",
    description="What answers at the address; it fills in what the harnesses need.",
    choices=tuple(KINDS),
    choice_labels=tuple(kind.label for kind in KINDS.values()),
)
ADDRESS = Setting(
    name="address",
    value_type=str,
    default="",
    label="Address",
    description="The endpoint's address, http or https; empty for the kind's own, where it "
    "has one.",
)
KEY = Setting(
    name="key",
    value_type=str,
    default="",
    label="Key",
    description="The key the endpoint is reached with, kept as a secret.",
    secret=True,
    checker="test",
    checker_label="Test connection",
)
HARNESSES = Setting(
    name="harnesses",
    value_type=str,
    default="",
    label="Harnesses",
    description="The agents that use this endpoint; only those its kind suits are offered.",
    offered="harnesses",
    items=SettingList(
        item="harness", fields=(ItemField(name="id", label="Harness id"),), shape="strings"
    ),
)
MODELS = Setting(
    name="models",
    value_type=str,
    default="",
    label="Models",
    description="The models offered, from the endpoint's own list; none ticked for the "
    "harness's own models.",
    offered="models",
    typed=True,
    items=SettingList(
        item="model",
        fields=(ItemField(name="id", label="Model id", example="model-id=Its name"),),
        shape="strings",
    ),
)
ADDRESS_VARIABLE = Setting(
    name="addressVariable",
    value_type=str,
    default="",
    label="Address variable",
    description="The environment variable the harness's program reads the address from.",
    offered="addressVariables",
    typed=True,
    advanced=True,
)
KEY_VARIABLE = Setting(
    name="keyVariable",
    value_type=str,
    default="",
    label="Key variable",
    description="The environment variable the harness's program reads the key from.",
    offered="keyVariables",
    typed=True,
    advanced=True,
)

SETTINGS = (KIND, ADDRESS, KEY, HARNESSES, MODELS, ADDRESS_VARIABLE, KEY_VARIABLE)


def unreachable(address: str) -> str | None:
    """Why the endpoint cannot be reached; None when it answers."""
    try:
        with urllib.request.urlopen(address, timeout=TIMEOUT) as answer:  # noqa: S310 - the check allows only http and https
            status = answer.status
    except urllib.error.HTTPError as error:
        status = error.code
        error.close()
    except (urllib.error.URLError, OSError) as error:
        why = getattr(error, "reason", error)
        return f"the endpoint cannot be reached: {why}"
    if status >= SERVER_ERROR:
        return f"the endpoint cannot be reached: it answers HTTP {status}"
    return None


def listed(text: str) -> list[str]:
    """The items of a list setting: a JSON list of strings, or the earlier form, separated by
    commas; a value that is neither gives none."""
    text = text.strip()
    if text.startswith("["):
        try:
            items = json.loads(text)
        except ValueError:
            return []
        return [item.strip() for item in items if isinstance(item, str) and item.strip()]
    return [item.strip() for item in text.split(",") if item.strip()]


def as_rows(text: str) -> str | None:
    """The value of the earlier form, separated by commas, as the JSON list Settings ticks;
    None when it is already a list or empty."""
    if not text.strip() or text.strip().startswith("["):
        return None
    return json.dumps(listed(text))


def described(harness: Mapping[str, Any]) -> Endpoint | None:
    """The endpoint a harness's entry of `kernel.harnesses.list` describes; None for a
    harness that takes none."""
    endpoint = harness.get("capabilities", {}).get("endpoint")
    if not endpoint:
        return None
    return Endpoint(
        provider=endpoint["provider"],
        address=endpoint.get("address"),
        key=endpoint.get("key", ""),
        gateway_key=endpoint.get("gatewayKey", ""),
        gateway_suffix=endpoint.get("gatewaySuffix", ""),
    )


class EndpointSource:
    def __init__(self, plugin: Plugin) -> None:
        self._plugin = plugin
        self._settings = {setting.name: plugin.setting(setting) for setting in SETTINGS}
        self._names: dict[str, str] = {}
        """The models' names, as the endpoint last listed them."""
        self._endpoints: dict[str, Endpoint | None] = {}
        """The endpoint each harness's program speaks, as `kernel.harnesses.list` last said."""

    def _value(self, setting: Setting[str]) -> str:
        return self._plugin.value(self._settings[setting.name])

    def stored(self, setting: Setting[str]) -> str:
        """The value of one of its settings, as stored."""
        return self._value(setting)

    def key(self, setting: Setting[str]) -> str:
        return self._settings[setting.name].key

    @property
    def id(self) -> str:
        return "endpoint"

    @property
    def name(self) -> str:
        return "An endpoint with a key"

    @property
    def kind(self) -> Kind:
        return KINDS.get(self._value(KIND), KINDS[""])

    @property
    def address(self) -> str:
        return self._value(ADDRESS) or self.kind.address

    async def read_harnesses(self) -> list[dict[str, Any]]:
        """Read the endpoint each harness's program speaks from the kernel's list."""
        found: list[dict[str, Any]] = (await self._plugin.call("kernel.harnesses.list"))[
            "harnesses"
        ]
        self._endpoints = {each["id"]: described(each) for each in found}
        return found

    def _suits(self, harness: str) -> bool:
        """Whether the harness's own endpoint speaks the kind's provider."""
        endpoint = self._endpoints.get(harness)
        return endpoint is not None and endpoint.provider in self.kind.providers

    def usable_by(self, harness: str) -> bool:
        """Whether the kind of endpoint can serve `harness`."""
        return not self.kind.providers or self._suits(harness)

    def serves(self, harness: str) -> bool:
        return harness in listed(self._value(HARNESSES)) and self.usable_by(harness)

    def _variables_of(self, harness: str) -> Variables | None:
        """The variables the harness's own endpoint description names for this kind, as
        the harness's program reads them: a gateway's key may come in its token variable."""
        endpoint = self._endpoints.get(harness)
        if endpoint is None or not self._suits(harness):
            return None
        if self.kind.gateway:
            key = endpoint.gateway_key or endpoint.key
            return Variables(endpoint.address or "", key, endpoint.gateway_suffix)
        return Variables(endpoint.address or "", endpoint.key)

    def _own_variable(self, harness: str, part: str) -> str:
        """The name the harness's own endpoint description gives the `part` variable."""
        endpoint = self._endpoints.get(harness)
        if endpoint is None:
            return ""
        if part == "address":
            return endpoint.address or ""
        return (endpoint.gateway_key or endpoint.key) if self.kind.gateway else endpoint.key

    def own_variables(self, part: str, names: Mapping[str, str]) -> str:
        """What the variable setting for `part` (`address` or `key`) means while empty, in
        words: the harness's own variable for each harness ticked that the kind suits, or
        for each it suits while none is, named by `names`."""
        if not self.kind.providers:
            return "None named: choose Other… to type one"
        ticked = [id for id in listed(self._value(HARNESSES)) if self._suits(id)]
        chosen = ticked or [id for id in self._endpoints if self._suits(id)]
        own = {id: self._own_variable(id, part) for id in chosen}
        own = {id: variable for id, variable in own.items() if variable}
        if not own:
            return "None named: choose Other… to type one"
        if len(set(own.values())) == 1:
            return f"Kind's own: {next(iter(own.values()))}"
        each = ", ".join(f"{variable} for {names.get(id, id)}" for id, variable in own.items())
        return f"Kind's own: {each}"

    def variables(self, harness: str) -> Variables | None:
        """The variables `harness` gets the address and the key in: those named under
        Advanced, or else the harness's own description of them; None while neither names
        them."""
        own = self._variables_of(harness)
        address = self._value(ADDRESS_VARIABLE) or (own.address if own else "")
        key = self._value(KEY_VARIABLE) or (own.key if own else "")
        if not (VARIABLE.fullmatch(address) and VARIABLE.fullmatch(key)):
            return None
        return Variables(address, key, own.suffix if own else "")

    async def models(self, harness: Harness) -> Sequence[Model]:
        await self.read_harnesses()
        ticked = listed(self._value(MODELS))
        if any("=" not in item and item not in self._names for item in ticked):
            with suppress(ListingError):
                await self.listing()
        given = []
        for item in ticked:
            id, _, name = item.partition("=")
            given.append(Model(id.strip(), name.strip() or self._names.get(id, id.strip())))
        return given or harness.capabilities.models

    async def listing(self) -> list[tuple[str, str]]:
        """The endpoint's models, read with the key, their names kept for the menus. Raises
        ListingError with what failed."""
        reason = self.unset(any_harness=True)
        if reason is not None:
            raise ListingError(f"Not ready: {reason}.", answered=False)
        found = await anyio.to_thread.run_sync(
            read_models, self.kind, self.address, self._value(KEY)
        )
        self._names.update(found)
        return found

    async def test(self) -> CheckResult:
        """Whether the endpoint answers at its address and takes the key, in plain words."""
        try:
            found = await self.listing()
        except ListingError as error:
            return CheckResult(ok=False, text=str(error))
        return CheckResult(
            ok=True, text=f"Connected: the endpoint takes the key and lists {len(found)} models."
        )

    def unset(self, *, any_harness: bool = False) -> str | None:
        """What its settings lack, or None when they are complete; the variables are asked
        of every harness ticked, unless `any_harness`."""
        address = urlsplit(self.address)
        if address.scheme not in ("http", "https") or not address.netloc:
            return "no http or https address is set"
        if not self._value(KEY):
            return "no key is set"
        if any_harness:
            return None
        named = (
            listed(self._value(HARNESSES))
            or [id for id in self._endpoints if self._suits(id)]
            or [""]
        )
        if any(self.variables(harness) is None for harness in named):
            return "the variables for the address and the key are not named"
        return None

    async def check(self, harness: str, place: str) -> SourceCheck:
        await self.read_harnesses()
        reason = self.unset()
        if reason is None and self.variables(harness) is None:
            reason = "the variables for the address and the key are not named"
        if reason is None and place == LOCAL:
            address = urlsplit(self.address).geturl()
            reason = await anyio.to_thread.run_sync(unreachable, address)
        return SourceCheck(usable=reason is None, reason=reason, private_environment=True)

    async def lines(self) -> Sequence[SetupLine]:
        """Its line of the set-up checklist, from its settings alone: the address is not
        asked, which a session's check does."""
        await self.read_harnesses()
        harnesses, reason = ", ".join(listed(self._value(HARNESSES))), self.unset()
        line = SetupLine(
            id="endpoint-source.endpoint",
            title=self.name,
            state="ready",
            reason=f"Set for {harnesses}; whether the address answers is checked at a start.",
        )
        update: dict[str, Any] = {}
        if not harnesses:
            update = {"state": "missing", "reason": "Not used: no harness is named to use it."}
            update["todo"] = "Name the harnesses, the address and the key, if you use one."
        elif reason is not None:
            update = {"state": "broken", "reason": f"Named for {harnesses}, but {reason}."}
            update["todo"] = "Complete its settings."
        if update:
            update["button"] = SetupButton(label="Open its settings", page="endpoint-source")
        return [line.model_copy(update=update)]

    async def launch(self, harness: str, model: str | None) -> SourceLaunch | None:  # noqa: ARG002 - the model goes to the harness itself
        await self.read_harnesses()
        variables = self.variables(harness)
        if variables is None:
            return None
        address = self.address.rstrip("/") + variables.suffix if variables.suffix else self.address
        return SourceLaunch({variables.address: address}, {variables.key: self._value(KEY)})

    def prices(self, harness: str) -> Mapping[str, Rates]:  # noqa: ARG002 - an endpoint's prices are not known
        return {}
