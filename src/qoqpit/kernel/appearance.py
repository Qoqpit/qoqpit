"""The page's own choices, kept as the kernel's settings so that every client follows them."""

from qoqpit.kernel.settings import Setting

SIZES = (12, 13, 14, 15, 16, 18, 20)

THEME = Setting(
    name="theme",
    value_type=str,
    default="system",
    label="Theme",
    description="The colours of every window: light, dark, or as the system is set.",
    choices=("system", "light", "dark"),
    choice_labels=("As the system", "Light", "Dark"),
    order=1,
)

TEXT_SIZE = Setting(
    name="textSize",
    value_type=int,
    default=14,
    label="Text size",
    description="The size of the text on this device.",
    scope="device",
    choices=SIZES,
    choice_labels=tuple(f"{size} px" for size in SIZES),
    order=2,
)

COPY_ON_DRAG = Setting(
    name="terminalCopyOnDrag",
    value_type=bool,
    default=True,
    label="Copy by dragging in the terminal",
    description=(
        "Text selected by dragging in a terminal is copied when the drag ends. "
        "The copy key works either way."
    ),
    order=3,
)
