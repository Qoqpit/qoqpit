from qoqpit.plugin_api import Plugin, Setting


def setup(plugin: Plugin) -> None:
    plugin.setting(
        Setting(
            name="greeting",
            value_type=str,
            default="Hello",
            label="Greeting",
            description="The words a new session starts with.",
            order=5,
        )
    )
    plugin.setting(
        Setting(
            name="notify",
            value_type=bool,
            default=False,
            label="Notify when ready",
            description="Show a notification when an agent waits for you.",
        )
    )
    plugin.setting(
        Setting(
            name="tone",
            value_type=str,
            default="calm",
            label="Tone",
            description="How the agent's answers sound.",
            choices=("calm", "brisk", "plain"),
            choice_labels=("Calm", "Brisk", "Plain"),
        )
    )
    plugin.setting(
        Setting(
            name="retries",
            value_type=int,
            default=3,
            label="Retries",
            description="How many times a failed step is tried again.",
            minimum=0,
            maximum=10,
        )
    )
    plugin.setting(
        Setting(
            name="volume",
            value_type=float,
            default=0.5,
            label="Volume",
            description="How loud the answers are read aloud.",
            minimum=0.0,
            maximum=1.0,
        )
    )
    plugin.setting(
        Setting(
            name="serviceKey",
            value_type=str,
            default="",
            label="Service key",
            description="The key of the speech service.",
            secret=True,
        )
    )
    plugin.setting(
        Setting(
            name="compact",
            value_type=bool,
            default=False,
            label="Compact rows",
            description="Fewer lines per session in the sidebar.",
            scope="device",
        )
    )
