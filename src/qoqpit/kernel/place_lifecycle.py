"""The optional lifecycle of a place, separate from terminal and file access."""

from datetime import datetime
from typing import Annotated, Literal, Protocol, runtime_checkable

from pydantic import Field, JsonValue

from qoqpit.kernel.api.table import ApiModel
from qoqpit.kernel.kinds import Contributions, Kind
from qoqpit.kernel.places import PLACES, Place, PlaceError

Phase = Literal["starting", "running", "stopping", "stopped", "deleting", "gone", "unknown"]
Action = Literal["start", "stop", "delete"]
OFFLINE = ("stopped", "gone")


class MachineDescription(ApiModel):
    name: Annotated[str, Field(min_length=1, max_length=80, pattern=r"^[^\r\n]*\S[^\r\n]*$")]
    options: dict[str, JsonValue] = Field(default_factory=dict)
    """Provider-specific options, validated by the provider."""


class MachineState(ApiModel):
    phase: Phase
    since: datetime
    """When the provider reported the change, or when it was first observed."""
    protected: bool
    """Whether stop and delete are blocked to protect the running kernel."""


class ProviderInfo(ApiModel):
    id: str
    name: str
    account: str | None
    reason: str | None = None


class LifecycleError(PlaceError):
    def __init__(self, reason: str, **details: JsonValue) -> None:
        super().__init__(reason)
        self.details = details


@runtime_checkable
class ManagedPlace(Place, Protocol):
    @property
    def machine(self) -> MachineState: ...

    async def change(self, action: Action) -> None:
        """Request the change and retain it until the provider confirms the new state."""
        ...


@runtime_checkable
class LifecycleProvider(Protocol):
    @property
    def id(self) -> str: ...

    @property
    def info(self) -> ProviderInfo: ...

    async def create(self, description: MachineDescription) -> ManagedPlace:
        """Create a place and register it immediately, even before discovery can see it."""
        ...


LIFECYCLE_PROVIDERS: Kind[LifecycleProvider] = Kind(
    "lifecycle-providers", LifecycleProvider, lambda provider: provider.id
)


def machine_state(contributions: Contributions, id: str) -> MachineState | None:
    item = contributions.of(PLACES).get(id)
    return (
        item.implementation.machine
        if item and isinstance(item.implementation, ManagedPlace)
        else None
    )
