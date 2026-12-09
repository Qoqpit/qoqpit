from qoqpit.plugin_api import (
    CheckResult,
    ItemField,
    NoParams,
    OfferedValue,
    OfferedValues,
    Plugin,
    Setting,
    SettingList,
)

FOUND = ("localhost/base:1", "localhost/python:3")
TAGS = ("fast", "small")
MARK = (
    "data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 8 8'%3E"
    "%3Crect width='8' height='8'/%3E%3C/svg%3E"
)


def setup(plugin: Plugin) -> None:
    image = plugin.setting(
        Setting(
            name="image",
            value_type=str,
            default="localhost/gone:0",
            label="Image",
            description="The image sessions start from.",
            offered="images",
            typed=True,
            checker="check",
            checker_label="Try it",
        )
    )
    plugin.setting(
        Setting(
            name="tags",
            value_type=str,
            default='["gone"]',
            label="Tags",
            description="The tags sessions carry.",
            offered="tags",
            typed=True,
            items=SettingList(
                item="tag", fields=(ItemField(name="tag", label="Tag"),), shape="strings"
            ),
        )
    )
    plugin.setting(
        Setting(
            name="key",
            value_type=str,
            default="",
            label="Key",
            description="The key the image registry takes.",
            secret=True,
            advanced=True,
        )
    )

    @plugin.method("images")
    async def images(_params: NoParams) -> OfferedValues:
        """The images found now."""
        return OfferedValues(values=[OfferedValue(value=name, label=name) for name in FOUND])

    @plugin.method("tags")
    async def tags(_params: NoParams) -> OfferedValues:
        """The tags found now, each with a mark."""
        return OfferedValues(values=[OfferedValue(value=tag, label=tag, mark=MARK) for tag in TAGS])

    @plugin.method("check")
    async def check(_params: NoParams) -> CheckResult:
        """Whether the chosen image is one found now."""
        chosen = plugin.value(image)
        if chosen in FOUND:
            return CheckResult(ok=True, text=f"{chosen} is installed.")
        return CheckResult(ok=False, text=f"{chosen} is not installed; choose another.")
