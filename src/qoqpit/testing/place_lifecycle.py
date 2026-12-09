"""Contract coverage and in-memory implementations of the optional lifecycle: a machine
provider, and a provider of places without a machine that it can forget."""

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime

import anyio
import pytest

from qoqpit.kernel.place_lifecycle import (
    Action,
    Deletion,
    DescribedPlace,
    FormField,
    LifecycleError,
    LifecycleProvider,
    MachineDescription,
    MachineState,
    ManagedPlace,
    Phase,
    PlaceAbout,
    PlaceForm,
    ProviderInfo,
    RemovablePlace,
)
from qoqpit.kernel.places import Place, PlaceState, PlaceUnreachableError
from qoqpit.testing.places import FakePlace

FAKE_FORM = PlaceForm(
    kind="Fake",
    summary="A machine in memory",
    icon="cloud",
    fields=[
        FormField(key="name", label="Name", required=True),
        FormField(key="size", label="Size", value="small", help="How large the machine is."),
    ],
)


class FakeManagedPlace(FakePlace):
    """A machine in memory, made by its provider unless `made` is false."""

    def __init__(
        self, id: str, name: str, changed: Callable[[ManagedPlace], None], *, made: bool = True
    ) -> None:
        super().__init__(id, name)
        self.machine = MachineState(phase="starting", since=datetime.now(UTC), protected=False)
        self.reachable = PlaceState(reachable=False, reason="the machine is starting")
        self.changed = changed
        self.made = made

    @property
    def about(self) -> PlaceAbout:
        delete = Deletion(action="Delete machine", effect="The machine goes with its disk.")
        return PlaceAbout(
            kind="Fake", icon="cloud", detail="In memory", delete=delete if self.made else None
        )

    async def settle(self, phase: Phase) -> None:
        if self.machine.phase != phase:
            self.machine = self.machine.model_copy(
                update={"phase": phase, "since": datetime.now(UTC)}
            )
            if phase == "stopped":
                for terminal in self.terminals_by_name.values():
                    for watcher in terminal.watchers:
                        watcher.put_nowait(b"")
                self.terminals_by_name.clear()
            self.reachable = PlaceState(
                reachable=phase == "running", reason=None if phase == "running" else phase
            )
            self.changed(self)

    async def change(self, action: Action) -> None:
        if self.machine.phase == "gone":
            raise LifecycleError("the machine is gone")
        phase: dict[Action, Phase] = {"start": "starting", "stop": "stopping", "delete": "deleting"}
        await self.settle(phase[action])


class FakeLifecycleProvider:
    """Makes machines in memory; with `refusal`, refuses to make one with that error."""

    id = "fake-provider"
    info = ProviderInfo(id=id, name="Fake", account="Test", form=FAKE_FORM)

    def __init__(
        self,
        register: Callable[[ManagedPlace], None],
        changed: Callable[[ManagedPlace], None] = lambda _: None,
    ) -> None:
        self.register, self.changed = register, changed
        self.places: list[FakeManagedPlace] = []
        self.refusal: LifecycleError | None = None

    async def create(self, description: MachineDescription) -> FakeManagedPlace:
        if self.refusal is not None:
            raise self.refusal
        if not set(description.options) <= {"size"} or description.options.get(
            "size", "small"
        ) not in ("small", "large"):
            raise LifecycleError("A fake machine is small or large.")
        id = f"fake-{len(self.places) + 1}"
        place = FakeManagedPlace(id, description.name, self.changed)
        self.places.append(place)
        self.register(place)
        return place


class FakeRemovablePlace(FakePlace):
    """A place without a machine that its provider added and forgets on `remove`."""

    def __init__(self, id: str, name: str, forget: Callable[[Place], None]) -> None:
        super().__init__(id, name)
        self.forget = forget

    @property
    def about(self) -> PlaceAbout:
        delete = Deletion(action="Remove place", effect="Qoqpit forgets it.")
        return PlaceAbout(kind="Remote", icon="remote", detail="In memory", delete=delete)

    async def remove(self) -> None:
        self.forget(self)


def phase_of(place: ManagedPlace) -> Phase:
    return place.machine.phase


@pytest.mark.anyio
class LifecycleContract:
    @pytest.fixture
    def lifecycle(self) -> LifecycleProvider:
        raise NotImplementedError

    @pytest.fixture
    def settle(self) -> Callable[[ManagedPlace, Phase], Awaitable[None]]:
        """Let the provider reach a phase, driving the test stand-in if needed."""
        raise NotImplementedError

    async def test_machine_lifecycle(
        self, lifecycle: LifecycleProvider, settle: Callable[[ManagedPlace, Phase], Awaitable[None]]
    ) -> None:
        assert isinstance(lifecycle, LifecycleProvider)
        place = await lifecycle.create(MachineDescription(name="Disposable"))
        assert isinstance(place, ManagedPlace)
        assert place.name == "Disposable"
        id = place.id
        assert phase_of(place) == "starting"
        first = place.machine.since
        await settle(place, "running")
        assert phase_of(place) == "running"
        assert place.machine.since >= first
        with anyio.fail_after(10):
            while not (await place.state()).reachable:  # noqa: ASYNC110 polls SSH readiness
                await anyio.sleep(0.1)
        await place.change("stop")
        assert phase_of(place) == "stopping"
        await settle(place, "stopped")
        stopped = place.machine
        assert stopped.phase == "stopped"
        assert not (await place.state()).reachable
        with pytest.raises(PlaceUnreachableError):
            await place.terminals()
        assert place.machine == stopped
        await place.change("start")
        assert phase_of(place) == "starting"
        await settle(place, "running")
        await place.change("delete")
        assert phase_of(place) == "deleting"
        await settle(place, "gone")
        assert phase_of(place) == "gone"
        assert place.id == id
        assert not (await place.state()).reachable


@pytest.mark.anyio
class FormContract:
    """A provider with a form: what it makes from its form's fields, said of itself."""

    @pytest.fixture
    def lifecycle(self) -> LifecycleProvider:
        raise NotImplementedError

    @pytest.fixture
    def description(self) -> MachineDescription:
        """What a person fills in the provider's form, as the page gives it."""
        raise NotImplementedError

    async def test_form_names_the_place_and_its_options(
        self, lifecycle: LifecycleProvider, description: MachineDescription
    ) -> None:
        form = lifecycle.info.form
        assert form is not None
        keys = [field.key for field in form.fields]
        assert keys[0] == "name"
        assert len(set(keys)) == len(keys)
        assert set(description.options) <= set(keys) - {"name"}

    async def test_a_place_made_from_the_form_says_what_it_is_and_can_be_deleted(
        self, lifecycle: LifecycleProvider, description: MachineDescription
    ) -> None:
        form = lifecycle.info.form
        assert form is not None
        place = await lifecycle.create(description)
        assert place.name == description.name
        assert isinstance(place, DescribedPlace)
        about = place.about
        assert (about.kind, about.icon, about.own) == (form.kind, form.icon, False)
        assert about.delete is not None
        assert isinstance(place, ManagedPlace | RemovablePlace)

    async def test_a_description_it_cannot_use_is_refused_with_the_reason(
        self, lifecycle: LifecycleProvider, description: MachineDescription
    ) -> None:
        unusable = dict.fromkeys(description.options, "\n")
        with pytest.raises(LifecycleError) as refused:
            await lifecycle.create(MachineDescription(name=description.name, options=unusable))
        assert str(refused.value)
