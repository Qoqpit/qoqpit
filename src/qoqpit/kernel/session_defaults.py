"""What a new session of each harness starts with when nothing else is named: its model
source, model, reasoning effort, permission mode and auto-compact size. They are Qoqpit's
own settings, given to the harness through its start options (`Capabilities.start`) for
that session only; nothing is written to the harness's own configuration. Until the person
picks a permission mode, a harness starts in its own default, one in which its agent acts
without asking (`StartChoices.permission_default`); a session keeps the mode it started
with, and one kept with none resumes, or is forked, in the default.

A harness without defaults of its own takes the source and model of the settings
`kernel.sessions.source` and `kernel.sessions.model`, which every harness shared before;
its first change keeps them as its own. An auto-compact size the settings do not keep is
the harness's own default (`StartChoices.compact_default`), where it names one.

Besides them, the settings the New session window opens with for every harness: the agent,
the place, the folder, whether to work in a separate Git worktree and whether to run in
PRoot (`WINDOW`). The page reads and writes them as any setting and draws them on Settings
→ Default sessions; a start names each of them, so the kernel itself never reads them."""

import json
from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from qoqpit.kernel.api.table import INVALID_PARAMS, ApiModel, Namespace, NoParams, RpcError
from qoqpit.kernel.harnesses import HARNESSES, Harness
from qoqpit.kernel.model_sources import MODEL_SOURCES
from qoqpit.kernel.session_records import NewSession
from qoqpit.kernel.settings import Setting, Settings
from qoqpit.kernel.start_choices import StartChoices

if TYPE_CHECKING:
    from qoqpit.kernel.session_sources import SessionSources

FIELDS = ("source", "model", "effort", "permission_mode", "compact")
NOTHING = StartChoices("", lambda _: ())
"""What a harness that declares no start choices offers."""


def stored_defaults(text: str) -> str | None:
    """Why the setting's text is not defaults by harness, or None when it is."""
    try:
        stored = json.loads(text)
    except ValueError:
        return "Input should be JSON"
    if not isinstance(stored, dict) or not all(
        isinstance(entry, dict) and all(isinstance(entry.get(name), str | None) for name in FIELDS)
        for entry in stored.values()
    ):
        return "Input should be an object of each harness's defaults"
    return None


DEFAULTS = Setting(
    name="sessions.defaults",
    value_type=str,
    default="{}",
    label="Default sessions",
    description="What a new session of each harness starts with, by harness; written "
    "through kernel.sessionDefaults.set.",
    listed=False,
    valid=stored_defaults,
)


AGENT = Setting(
    name="sessions.harness",
    value_type=str,
    default="",
    label="Agent",
    description="The agent a new session starts with; empty for the first one offered.",
    listed=False,
)
PLACE = Setting(
    name="sessions.place",
    value_type=str,
    default="",
    label="Place",
    description="Where a new session runs; empty for the first place that can be reached.",
    listed=False,
)
FOLDER = Setting(
    name="sessions.folder",
    value_type=str,
    default="",
    label="Folder",
    description="The folder a new session works in; empty for the folder of the last session.",
    listed=False,
)
WORKTREE = Setting(
    name="sessions.worktree",
    value_type=str,
    default="repository",
    label="Work in",
    description="Whether a new session in a Git repository works in a separate worktree.",
    choices=("repository", "never"),
    choice_labels=("A separate Git worktree where it can", "The folder itself"),
    listed=False,
)
PROOT = Setting(
    name="sessions.proot",
    value_type=bool,
    default=False,
    label="Run in PRoot",
    description="Start new sessions with separate user settings, in PRoot.",
    listed=False,
)
WINDOW = (AGENT, PLACE, FOLDER, WORKTREE, PROOT)
"""What the New session window opens with, in its order."""


class StartMode(ApiModel):
    id: str
    name: str
    note: str
    """What the agent may do in it, in plain words."""
    unattended: bool
    """Whether the agent acts in it without asking the person first."""


class StartInfo(ApiModel):
    """What a new session of the harness can start with besides its model."""

    efforts: list[str]
    """The efforts offered with the harness's default model; a model's own are listed
    with it (`kernel.modelSources.list`)."""
    permission_modes: list[StartMode]
    compact: list[str]
    """The auto-compact sizes, such as `auto`, `200k` and `1m`; empty where it takes none."""
    permission_default: str | None = None
    """The permission mode a new session starts in until the person picks another, one in
    which the agent acts without asking; null where the harness's own is the default."""
    compact_default: str | None = None
    """The size a new session starts with where nothing names one; None for the program's
    own."""


def start_info(choices: StartChoices | None) -> StartInfo | None:
    if choices is None:
        return None
    return StartInfo(
        efforts=list(choices.efforts),
        permission_modes=[
            StartMode(id=mode.id, name=mode.name, note=mode.note, unattended=mode.unattended)
            for mode in choices.permission_modes
        ],
        compact=list(choices.compact),
        permission_default=choices.permission_default,
        compact_default=choices.compact_default,
    )


class HarnessDefaults(ApiModel):
    """A harness's defaults for a new session, each None for the harness's own."""

    harness: str
    source: str | None = None
    """The model source; None for the setting kernel.sessions.source."""
    model: str | None = None
    """Used when the source gives it."""
    effort: str | None = None
    """Used when the model takes it."""
    permission_mode: str | None = None
    """Listed as the harness's `permissionDefault` until the person picks another; null
    kept, or set, goes back to it."""
    compact: str | None = None
    """None for the harness's own default size (`StartChoices.compact_default`)."""


class DefaultsList(ApiModel):
    harnesses: list[HarnessDefaults]
    """Every harness's, including a harness's defaults not changed yet."""


@dataclass(frozen=True)
class Starting:
    """The effort, permission mode and auto-compact size a new session starts with."""

    effort: str | None = None
    permission_mode: str | None = None
    compact: str | None = None


def picked(value: str | None, default: str | None, offered: Sequence[str], what: str) -> str | None:
    """The value named, refused when not offered, else the default when it is offered."""
    if value is None:
        return default if default in offered else None
    if value not in offered:
        raise RpcError(INVALID_PARAMS, f"The harness offers no such {what}", {what: value})
    return value


@dataclass
class SessionDefaults:
    settings: Settings
    source: Setting[str]
    model: Setting[str]

    def __post_init__(self) -> None:
        self.setting = self.settings.declare("kernel", DEFAULTS)
        for text in (AGENT, PLACE, FOLDER, WORKTREE):
            self.settings.declare("kernel", text)
        self.settings.declare("kernel", PROOT)

    def stored(self) -> dict[str, dict[str, Any]]:
        stored: dict[str, dict[str, Any]] = json.loads(self.settings.value(self.setting))
        return stored

    def of(self, harness: str, start: StartChoices | None = None) -> HarnessDefaults:
        """The harness's defaults; with its start choices, the permission mode and the
        auto-compact size not picked are the ones its sessions start with."""
        entry = self.stored().get(harness)
        if entry is None:
            model = self.settings.value(self.model) or None
            defaults = HarnessDefaults(harness=harness, model=model)
        else:
            defaults = HarnessDefaults(
                harness=harness, **{name: entry.get(name) for name in FIELDS}
            )
        if start is None:
            return defaults
        own = {
            "permission_mode": defaults.permission_mode or start.permission_default,
            "compact": defaults.compact or start.compact_default,
        }
        return defaults.model_copy(update=own)

    def starting(
        self, params: NewSession, harness: Harness, model_efforts: Sequence[str]
    ) -> Starting:
        """The start choices of a new session: those named, else the harness's defaults
        that it and the model take; refused when a named one is not offered."""
        choices = harness.capabilities.start or NOTHING
        defaults = (
            self.of(harness.id, choices) if params.use_defaults else HarnessDefaults(harness="")
        )
        modes = [mode.id for mode in choices.permission_modes]
        efforts = model_efforts or choices.efforts
        return Starting(
            picked(params.effort, defaults.effort, efforts, "effort"),
            picked(params.permission_mode, defaults.permission_mode, modes, "permission mode"),
            picked(params.compact, defaults.compact, choices.compact, "auto-compact size"),
        )

    def permission_mode(self, kept: str | None, harness: Harness) -> str | None:
        """A session's permission mode `kept`, else, for one kept with none, such as one
        started before its harness named a default, the harness's default."""
        if kept is not None:
            return kept
        choices = harness.capabilities.start or NOTHING
        modes = [mode.id for mode in choices.permission_modes]
        return picked(None, self.of(harness.id, choices).permission_mode, modes, "permission mode")

    async def keep(self, defaults: HarnessDefaults, harness: Harness) -> HarnessDefaults:
        choices = harness.capabilities.start or NOTHING
        efforts = [*choices.efforts, *(e for m in harness.capabilities.models for e in m.efforts)]
        picked(defaults.effort, None, efforts, "effort")
        modes = [mode.id for mode in choices.permission_modes]
        picked(defaults.permission_mode, None, modes, "permission mode")
        picked(defaults.compact, None, choices.compact, "auto-compact size")
        entry = defaults.model_dump(include=set(FIELDS), by_alias=False)
        stored = {**self.stored(), harness.id: entry}
        await self.settings.write(self.setting.key, json.dumps(stored, sort_keys=True))
        return self.of(harness.id, choices)


def declare(kernel: Namespace, sources: "SessionSources") -> None:
    defaults = sources.defaults

    @kernel.method("sessionDefaults.list")
    async def list_defaults(_params: NoParams) -> DefaultsList:
        """Each harness's defaults for a new session (Settings → Default sessions)."""
        harnesses = sorted(sources.contributions.of(HARNESSES))
        return DefaultsList(
            harnesses=[
                defaults.of(harness, sources.harness(harness).capabilities.start)
                for harness in harnesses
            ]
        )

    @kernel.method("sessionDefaults.set", finish_on_disconnect=True)
    async def set_defaults(params: HarnessDefaults) -> HarnessDefaults:
        """Keep a harness's defaults for a new session, all of them at once. The model and
        effort are checked when a session starts, as the models depend on the computer
        and account; there a default the model does not take is left to the harness."""
        harness = sources.harness(params.harness)
        if params.source is not None:
            contribution = sources.contributions.of(MODEL_SOURCES).get(params.source)
            if contribution is None or not contribution.implementation.serves(harness.id):
                data = {"source": params.source, "harness": harness.id}
                raise RpcError(INVALID_PARAMS, "The model source does not serve the harness", data)
        return await defaults.keep(params, harness)
