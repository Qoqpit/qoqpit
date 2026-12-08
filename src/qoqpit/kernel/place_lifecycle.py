"""The optional lifecycle of a place, separate from terminal and file access, and what a
place and its provider say of themselves for people: its kind, a line about it, whether it
can be deleted, and the short form that makes a new one."""

from datetime import datetime
from typing import Annotated, Literal, Protocol, runtime_checkable

from pydantic import Field, JsonValue

from qoqpit.kernel.api.table import ApiModel
from qoqpit.kernel.kinds import Contributions, Kind
from qoqpit.kernel.places import PLACES, Place, PlaceError

Phase = Literal["starting", "running", "stopping", "stopped", "deleting", "gone", "unknown"]
Action = Literal["start", "stop", "delete"]
OFFLINE = ("stopped", "gone")
Icon = Literal["computer", "cloud", "remote", "container"]
"""The drawing a kind of place is shown with: a computer, a machine in a cloud, another
computer reached over a connection, or a container."""
FieldKey = Annotated[str, Field(pattern=r"^[a-z][A-Za-z0-9]{0,39}$")]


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


class FormChoice(ApiModel):
    value: str
    label: str


class FormField(ApiModel):
    key: FieldKey
    """`name` is the new place's name; any other key is one of its `options`."""
    label: str
    help: str | None = None
    """One line under the field: what it takes, or what an empty field means."""
    placeholder: str | None = None
    required: bool = False
    value: str = ""
    """What the field holds at first."""
    choices: list[FormChoice] = Field(default_factory=list, exclude_if=lambda value: not value)
    """When given, the value is one of these."""


class PlaceForm(ApiModel):
    """The short form a provider makes a new place from."""

    kind: str
    """What its kind of place is called, in a word or two, as `PlaceAbout.kind`."""
    summary: str
    """A few words on what such a place is."""
    icon: Icon
    fields: list[FormField]


class ProviderInfo(ApiModel):
    id: str
    name: str
    account: str | None
    reason: str | None = None
    form: PlaceForm | None = Field(default=None, exclude_if=lambda value: value is None)
    """The form of a new place; a provider without one makes places through the API only."""


class Deletion(ApiModel):
    action: str
    """The button that deletes the place, such as "Delete machine"."""
    effect: str
    """What deleting does, in a sentence said before it is done."""


class PlaceAbout(ApiModel):
    """What a place says of itself for people."""

    kind: str
    """What its kind is called, in a word or two."""
    icon: Icon
    detail: str | None = None
    """One line of what is known of it, such as its address or its machine's class."""
    own: bool = False
    """Whether it is the kernel's own computer, which is never stopped or deleted."""
    delete: Deletion | None = None
    """How it is deleted, for a place Qoqpit made; None for one it may not delete."""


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
class DescribedPlace(Protocol):
    """A place that says of itself what people are shown of it."""

    @property
    def about(self) -> PlaceAbout: ...


@runtime_checkable
class RemovablePlace(Protocol):
    """A place without a machine that Qoqpit added and can forget, such as another
    computer it reaches; nothing outside Qoqpit is deleted with it."""

    async def remove(self) -> None:
        """Withdraw the place from `PLACES` and keep it no more."""
        ...


@runtime_checkable
class LifecycleProvider(Protocol):
    @property
    def id(self) -> str: ...

    @property
    def info(self) -> ProviderInfo: ...

    async def create(self, description: MachineDescription) -> Place:
        """Create a place and register it immediately, even before discovery can see it:
        a `ManagedPlace` for a machine, or a `RemovablePlace` for a place without one."""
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
