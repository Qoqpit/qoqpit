from qoqpit.plugin_api import NoParams, OfferedValue, OfferedValues, Plugin, Setting

FOUND = ("localhost/base:1", "localhost/python:3")


def setup(plugin: Plugin) -> None:
    plugin.setting(
        Setting(
            name="image",
            value_type=str,
            default="localhost/gone:0",
            label="Image",
            description="The image sessions start from.",
            offered="images",
        )
    )

    @plugin.method("images")
    async def images(_params: NoParams) -> OfferedValues:
        """The images found now."""
        return OfferedValues(values=[OfferedValue(value=name, label=name) for name in FOUND])
