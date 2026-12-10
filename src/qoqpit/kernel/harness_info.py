"""What the API says of the harnesses the enabled plugins give (`kernel.harnesses.list`)."""

from pydantic import Field

from qoqpit.kernel.api.table import ApiModel
from qoqpit.kernel.harness_capabilities import Endpoint, EndpointProvider
from qoqpit.kernel.harnesses import ChangeKind
from qoqpit.kernel.session_defaults import StartInfo


class ModelInfo(ApiModel):
    id: str
    name: str


class EndpointInfo(ApiModel):
    provider: EndpointProvider
    """The API's vendor, such as `anthropic` or `openai`."""
    address: str | None = Field(default=None, exclude_if=lambda value: value is None)
    """The environment variable its program reads an endpoint's address from; absent where
    it has none."""
    key: str = ""
    """The environment variable its program reads the key from."""
    gateway_key: str | None = Field(default=None, exclude_if=lambda value: not value)
    """The variable it reads a gateway's key from, where that is not `key`."""
    gateway_suffix: str | None = Field(default=None, exclude_if=lambda value: not value)
    """What a gateway's address needs after it for this harness, such as `/v1`."""


def endpoint_info(endpoint: Endpoint | None) -> EndpointInfo | None:
    """What the API says of a harness's endpoint; None for a harness that takes none."""
    if endpoint is None:
        return None
    return EndpointInfo(
        provider=endpoint.provider,
        address=endpoint.address,
        key=endpoint.key,
        gateway_key=endpoint.gateway_key or None,
        gateway_suffix=endpoint.gateway_suffix or None,
    )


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
    endpoint: EndpointInfo | None = Field(default=None, exclude_if=lambda value: value is None)
    """The API endpoint its program reads the address and the key from; absent for a
    harness that takes none (`kernel.modelSources.*`)."""


class HarnessInfo(ApiModel):
    id: str
    name: str
    plugin: str
    capabilities: CapabilitiesInfo
    mark: str | None = Field(default=None, exclude_if=lambda value: value is None)
    """Where the kernel serves the mark its plugin gives; absent for the letters of its name."""


class HarnessList(ApiModel):
    harnesses: list[HarnessInfo]
