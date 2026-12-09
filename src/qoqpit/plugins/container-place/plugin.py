"""Use an installed local Podman image to run sessions: the built-in container place with
the image of its setting, chosen from the images installed (`container-place.images`), and
more of them, each with an image of its own, added from the page's New place form, which
this plugin supplies, and kept in a setting that Settings does not draw: Places adds and
removes them."""

import json
import re
from collections.abc import Callable
from typing import TYPE_CHECKING, Annotated

import anyio
from pydantic import StringConstraints, TypeAdapter, ValidationError

from qoqpit.plugin_api import (
    DEFAULT_IMAGE,
    LIFECYCLE_PROVIDERS,
    PLACES,
    ApiModel,
    ContainerPlace,
    Deletion,
    FormField,
    LifecycleError,
    MachineDescription,
    NoParams,
    OfferedValue,
    OfferedValues,
    PlaceAbout,
    PlaceForm,
    PlaceUnreachableError,
    Plugin,
    ProviderInfo,
    Setting,
    installed_images,
)

if TYPE_CHECKING:
    from anyio.abc import TaskGroup

IMAGE = r"^[a-zA-Z0-9][a-zA-Z0-9._/:@-]{0,254}$"
FORM = PlaceForm(
    kind="Container",
    summary="On this computer",
    icon="container",
    fields=[
        FormField(key="name", label="Name", required=True, placeholder="Python 3.13 sessions"),
        FormField(
            key="image",
            label="Image",
            required=True,
            value=DEFAULT_IMAGE,
            help="A Podman image installed on this computer.",
        ),
    ],
)
FORGET = Deletion(
    action="Remove place",
    effect="Qoqpit forgets this place. The image stays installed.",
)


class Kept(ApiModel):
    id: Annotated[str, StringConstraints(pattern=r"^container-[a-z0-9-]{1,40}$")]
    name: Annotated[str, StringConstraints(pattern=r"^[^\n\r]*\S[^\n\r]*$", max_length=80)]
    image: Annotated[str, StringConstraints(pattern=IMAGE)]


KEPT = TypeAdapter(list[Kept])


def fixed(image: str) -> Callable[[], str]:
    return lambda: image


def new_id(name: str, taken: set[str]) -> str:
    base = f"container-{re.sub(r'[^a-z0-9]+', '-', name.lower()).strip('-')[:30] or 'place'}"
    id, number = base, 2
    while id in taken:
        id, number = f"{base}-{number}", number + 1
    return id


class Container(ContainerPlace):
    def __init__(self, provider: "Provider", image: Callable[[], str], kept: Kept | None) -> None:
        root = provider.plugin.data
        if kept is None:
            super().__init__(root, image)
        else:
            folder = None if root is None else root / "places" / kept.id
            super().__init__(folder, image, id=kept.id, name=kept.name)
        self.provider, self.kept = provider, kept
        self.scope = anyio.CancelScope()

    @property
    def about(self) -> PlaceAbout:
        delete = None if self.kept is None else FORGET
        return PlaceAbout(kind="Container", icon="container", detail=self.image(), delete=delete)

    async def remove(self) -> None:
        await self.provider.forget(self)

    async def retained(self) -> set[str]:
        listing = await self.provider.plugin.call("kernel.sessions.list")
        return {
            session["id"]
            for session in listing["sessions"]
            if session["place"] == self.id and session["state"] != "ended"
        }

    async def sweep(self) -> None:
        with self.scope:
            await self.maintain(self.retained)


class Provider:
    id = "container-place"
    info = ProviderInfo(id=id, name="Container", account=None, form=FORM)

    def __init__(self, plugin: Plugin, setting: Setting[str]) -> None:
        self.plugin, self.setting = plugin, setting
        self.places: dict[str, Container] = {}
        self.group: TaskGroup | None = None

    def add(self, place: Container) -> Container:
        self.plugin.contribute(PLACES, place)
        self.plugin.on_close(place.close)
        self.places[place.id] = place
        if self.group is not None:
            self.group.start_soon(place.sweep)
        return place

    async def keep(self, kept: list[Kept]) -> None:
        value = json.dumps(KEPT.dump_python(kept, mode="json"))
        key = f"{self.plugin.id}.{self.setting.name}"
        await self.plugin.call("kernel.settings.set", {"key": key, "value": value})

    async def create(self, description: MachineDescription) -> Container:
        image = str(description.options.get("image", "")).strip()
        kept = KEPT.validate_json(self.plugin.value(self.setting))
        try:
            new = Kept(
                id=new_id(description.name, {each.id for each in kept} | set(self.places)),
                name=description.name,
                image=image,
            )
        except ValidationError:
            raise LifecycleError(f"Name an installed image, such as {DEFAULT_IMAGE}.") from None
        await self.keep([*kept, new])
        return self.add(Container(self, fixed(new.image), new))

    async def forget(self, place: Container) -> None:
        kept = KEPT.validate_json(self.plugin.value(self.setting))
        await self.keep([each for each in kept if each.id != place.id])
        if self.places.pop(place.id, None) is not None:
            self.plugin.uncontribute(PLACES, place)
        place.scope.cancel()
        await place.close()

    async def sweep(self) -> None:
        async with anyio.create_task_group() as group:
            self.group = group
            for place in self.places.values():
                group.start_soon(place.sweep)
            try:
                await anyio.sleep_forever()
            finally:
                self.group = None


def setup(plugin: Plugin) -> None:
    image = plugin.setting(
        Setting(
            name="image",
            value_type=str,
            default=DEFAULT_IMAGE,
            label="Container image",
            description="The image of Container on this computer, from those installed in Podman.",
            offered="images",
        )
    )
    setting = plugin.setting(
        Setting(
            name="places",
            value_type=str,
            default="[]",
            label="More container places",
            description="Container places with an image of their own; Places → New place adds "
            "one and its page removes it.",
            listed=False,
        )
    )
    provider = Provider(plugin, setting)

    @plugin.method("images")
    async def images(_params: NoParams) -> OfferedValues:
        """The images installed in this computer's Podman, which Container image is chosen
        from, or why they could not be listed."""
        try:
            names = await installed_images()
        except PlaceUnreachableError as error:
            return OfferedValues(values=[], reason=str(error))
        return OfferedValues(values=[OfferedValue(value=name, label=name) for name in names])

    provider.add(Container(provider, lambda: plugin.value(image), None))
    for kept in KEPT.validate_json(plugin.value(setting)):
        provider.add(Container(provider, fixed(kept.image), kept))
    plugin.contribute(LIFECYCLE_PROVIDERS, provider)
    plugin.run(provider.sweep)
