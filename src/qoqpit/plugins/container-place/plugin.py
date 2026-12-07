"""Use an installed local Podman image to run sessions."""

from qoqpit.plugin_api import DEFAULT_IMAGE, PLACES, ContainerPlace, Plugin, Setting


def setup(plugin: Plugin) -> None:
    image = plugin.setting(
        Setting(
            name="image",
            value_type=str,
            default=DEFAULT_IMAGE,
            label="Container image",
            description="A locally installed Podman image for container sessions.",
        )
    )
    place = ContainerPlace(plugin.data, lambda: plugin.value(image))

    async def retained() -> set[str]:
        listing = await plugin.call("kernel.sessions.list")
        return {
            session["id"]
            for session in listing["sessions"]
            if session["place"] == place.id and session["state"] != "ended"
        }

    async def maintain() -> None:
        await place.maintain(retained)

    plugin.contribute(PLACES, place)
    plugin.on_close(place.close)
    plugin.run(maintain)
