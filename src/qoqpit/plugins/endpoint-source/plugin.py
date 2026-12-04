"""A model source: an endpoint, a vendor's API or a company gateway, at an address and
with a key. The harness is started with the address and the key in the environment
variables its program reads them from, named in the settings; the key is a secret.

Its check reads the settings, then asks the address for an answer within `TIMEOUT`
seconds, off the event loop and without the key: an answer with a status below 500
shows that the endpoint can be reached, not that it accepts the key or serves a model.

The key is kept on the kernel's computer, so for now the source works only in the
local place, and says so for every other.
"""

import re
import urllib.error
import urllib.request
from collections.abc import Mapping, Sequence
from urllib.parse import urlsplit

import anyio.to_thread

from qoqpit.plugin_api import (
    MODEL_SOURCES,
    Harness,
    Model,
    Plugin,
    Rates,
    Setting,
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

    async def check(self, harness: str, place: str) -> SourceCheck:  # noqa: ARG002 - every harness it serves needs the same
        address = urlsplit(self._value(ADDRESS))
        variables = (self._value(ADDRESS_VARIABLE), self._value(KEY_VARIABLE))
        reason = None
        if address.scheme not in ("http", "https") or not address.netloc:
            reason = "no http or https address is set"
        elif not self._value(KEY):
            reason = "no key is set"
        elif not all(VARIABLE.fullmatch(variable) for variable in variables):
            reason = "the variables for the address and the key are not named"
        elif place != LOCAL:
            reason = "for now it works only on this computer, where its key is kept"
        else:
            reason = await anyio.to_thread.run_sync(unreachable, address.geturl())
        return SourceCheck(usable=reason is None, reason=reason)

    async def launch(self, harness: str, model: str | None) -> SourceLaunch | None:  # noqa: ARG002 - the model goes to the harness itself
        address = {self._value(ADDRESS_VARIABLE): self._value(ADDRESS)}
        return SourceLaunch(address, {self._value(KEY_VARIABLE): self._value(KEY)})

    def prices(self, harness: str) -> Mapping[str, Rates]:  # noqa: ARG002 - an endpoint's prices are not known
        return {}


def setup(plugin: Plugin) -> None:
    plugin.contribute(MODEL_SOURCES, EndpointSource(plugin))
