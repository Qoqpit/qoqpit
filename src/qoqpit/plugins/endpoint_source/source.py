"""A model source: an endpoint, a vendor's API or a company gateway, at an address and
with a key. The harness is started with the address and the key in the environment
variables its program reads them from, named in the settings; the key is a secret.

Its check validates the settings. For a local launch it also asks the address for
an answer without the key, since the harness will reach it from the same computer.
Remote launches depend on the place's private launch environment and the harness's
own connection to the endpoint.
"""

import re
import urllib.error
import urllib.request
from collections.abc import Mapping, Sequence
from typing import Any
from urllib.parse import urlsplit

import anyio.to_thread

from qoqpit.plugin_api import (
    Harness,
    Model,
    Plugin,
    Rates,
    Setting,
    SetupButton,
    SetupLine,
    SourceCheck,
    SourceLaunch,
)

LOCAL = "local"
TIMEOUT = 3.0
"""Seconds the endpoint has to answer the check."""
SERVER_ERROR = 500
VARIABLE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")

ADDRESS = Setting(
    name="address",
    value_type=str,
    default="",
    label="Address",
    description="The endpoint's address, http or https.",
)
KEY = Setting(
    name="key",
    value_type=str,
    default="",
    label="Key",
    description="The key the endpoint is reached with.",
    secret=True,
)
HARNESSES = Setting(
    name="harnesses",
    value_type=str,
    default="",
    label="Harnesses",
    description="The ids of the harnesses that use this endpoint, separated by commas.",
)
ADDRESS_VARIABLE = Setting(
    name="addressVariable",
    value_type=str,
    default="",
    label="Address variable",
    description="The environment variable the harness's program reads the address from.",
)
KEY_VARIABLE = Setting(
    name="keyVariable",
    value_type=str,
    default="",
    label="Key variable",
    description="The environment variable the harness's program reads the key from.",
)
MODELS = Setting(
    name="models",
    value_type=str,
    default="",
    label="Models",
    description="The endpoint's models, as id=name separated by commas, the id as the "
    "harness takes it; empty for the harness's own models.",
)

SETTINGS = (ADDRESS, KEY, HARNESSES, ADDRESS_VARIABLE, KEY_VARIABLE, MODELS)


def unreachable(address: str) -> str | None:
    """Why the endpoint cannot be reached; None when it answers."""
    try:
        with urllib.request.urlopen(address, timeout=TIMEOUT) as answer:  # noqa: S310 - the check allows only http and https
            status = answer.status
    except urllib.error.HTTPError as error:
        status = error.code
    except (urllib.error.URLError, OSError) as error:
        why = getattr(error, "reason", error)
        return f"the endpoint cannot be reached: {why}"
    if status >= SERVER_ERROR:
        return f"the endpoint cannot be reached: it answers HTTP {status}"
    return None


def listed(text: str) -> list[str]:
    return [item.strip() for item in text.split(",") if item.strip()]


class EndpointSource:
    def __init__(self, plugin: Plugin) -> None:
        self._plugin = plugin
        self._settings = {setting.name: plugin.setting(setting) for setting in SETTINGS}

    def _value(self, setting: Setting[str]) -> str:
        return self._plugin.value(self._settings[setting.name])

    @property
    def id(self) -> str:
        return "endpoint"

    @property
    def name(self) -> str:
        return "An endpoint with a key"

    def serves(self, harness: str) -> bool:
        return harness in listed(self._value(HARNESSES))

    async def models(self, harness: Harness) -> Sequence[Model]:
        given = []
        for item in listed(self._value(MODELS)):
            id, _, name = item.partition("=")
            given.append(Model(id.strip(), name.strip() or id.strip()))
        return given or harness.capabilities.models

    def unset(self) -> str | None:
        """What its settings lack, or None when they are complete."""
        address = urlsplit(self._value(ADDRESS))
        variables = (self._value(ADDRESS_VARIABLE), self._value(KEY_VARIABLE))
        if address.scheme not in ("http", "https") or not address.netloc:
            return "no http or https address is set"
        if not self._value(KEY):
            return "no key is set"
        if not all(VARIABLE.fullmatch(variable) for variable in variables):
            return "the variables for the address and the key are not named"
        return None

    async def check(self, harness: str, place: str) -> SourceCheck:  # noqa: ARG002 - every harness it serves needs the same
        reason = self.unset()
        if reason is None and place == LOCAL:
            address = urlsplit(self._value(ADDRESS)).geturl()
            reason = await anyio.to_thread.run_sync(unreachable, address)
        return SourceCheck(usable=reason is None, reason=reason, private_environment=True)

    async def lines(self) -> Sequence[SetupLine]:
        """Its line of the set-up checklist, from its settings alone: the address is not
        asked, which a session's check does."""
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
        address = {self._value(ADDRESS_VARIABLE): self._value(ADDRESS)}
        return SourceLaunch(address, {self._value(KEY_VARIABLE): self._value(KEY)})

    def prices(self, harness: str) -> Mapping[str, Rates]:  # noqa: ARG002 - an endpoint's prices are not known
        return {}
