"""Model sources: where a session's model comes from, and what a launch needs for it.

The same harness can get its model from the login it already has on the computer, a
key for a vendor's API, a company gateway or a model served locally. A model source
says which harnesses it serves, which models it gives each of them, under the name the
harness takes and a name for people, and what the harness must be started with to use
it. A harness never reads a source's settings: the kernel asks the source, and hands
what it gives to the harness's launch.

The built-in source is the harness's own login: it adds nothing to a launch and gives
the harness's own models, so a person signed in to their harness needs no configuration.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from qoqpit.kernel.harnesses import Harness, Model, SourceLaunch
from qoqpit.kernel.kinds import Kind
from qoqpit.kernel.prices import Rates

OWN_LOGIN = "own"
"""The built-in source's id."""


@dataclass(frozen=True)
class SourceCheck:
    usable: bool
    reason: str | None = None
    """Why the source cannot be used now."""
    private_environment: bool = False
    """Whether this source needs a place that can pass secrets only to the harness."""

    def __post_init__(self) -> None:
        if self.usable != (self.reason is None):
            raise ValueError("a source has a reason exactly when it cannot be used")


@runtime_checkable
class ModelSource(Protocol):
    """A model source.

    `id` is lowercase letters, digits and dashes, starting with a letter; `name` is one
    line for people. Every method answers for one harness, by its id, and only for a
    harness the source serves.
    """

    @property
    def id(self) -> str: ...

    @property
    def name(self) -> str: ...

    def serves(self, harness: str) -> bool: ...

    async def models(self, harness: Harness) -> Sequence[Model]:
        """The models it gives the harness, `id` as the harness takes it."""
        ...

    async def check(self, harness: str, place: str) -> SourceCheck:
        """Whether a session of the harness in the place can use it now, and why not."""
        ...

    async def launch(self, harness: str, model: str | None) -> SourceLaunch | None:
        """What the harness must be started with to use the model, one of `models`, or
        its own default; None to start it as it is, with its own login and models."""
        ...

    def prices(self, harness: str) -> Mapping[str, Rates]:
        """The prices of the models it knows them for, by model id; empty for none."""
        ...


@dataclass(frozen=True)
class OwnLogin:
    """The harness's own login: nothing added to a launch, the harness's own models."""

    id: str = OWN_LOGIN
    name: str = "The harness's own login"

    def serves(self, harness: str) -> bool:  # noqa: ARG002 - every harness has its own login
        return True

    async def models(self, harness: Harness) -> Sequence[Model]:
        return harness.capabilities.models

    async def check(self, harness: str, place: str) -> SourceCheck:  # noqa: ARG002 - a harness signs in by itself
        return SourceCheck(usable=True)

    async def launch(self, harness: str, model: str | None) -> SourceLaunch | None:  # noqa: ARG002 - nothing to add
        return None

    def prices(self, harness: str) -> Mapping[str, Rates]:  # noqa: ARG002 - its prices are the harness's
        return {}


MODEL_SOURCES: Kind[ModelSource] = Kind("model-sources", ModelSource, lambda source: source.id)
