"""The account part of Ona's settings: the configurations kept for Qoqpit and their contexts,
the kernel's own environment by name, and a check that says in plain words whether Ona
answers. A change of any of them sets the plugin up again at once."""

import os
import runpy
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol, cast

import anyio

from qoqpit.plugin_api import (
    CheckResult,
    LifecycleError,
    NoParams,
    OfferedValue,
    OfferedValues,
    Plugin,
    Setting,
)

if TYPE_CHECKING:
    from collections.abc import Callable

configuration = runpy.run_path(str(Path(__file__).with_name("configure.py")))
CONFIG = cast("Setting[str]", configuration["CONFIG"])
CONTEXT = cast("Setting[str]", configuration["CONTEXT"])
HOST = cast("Setting[str]", configuration["HOST"])
personal = cast("Callable[[Path], bool]", configuration["personal"])
read_contexts = cast("Callable[[Path], tuple[list[str], str]]", configuration["contexts"])
FOUND = 20
"""The most configurations offered."""
CONFIGS = ("configuration.yaml", ".local/state/*/configuration.yaml", ".*/ona.yaml")
"""Where a configuration kept for Qoqpit is looked for: in the plugin's data folder, then
in the home folder."""


class Answering(Protocol):
    """What the account part reads of a running provider."""

    own: str | None
    environments: dict[str, Any]

    async def check_account(self) -> Any: ...


def found_configs(home: Path, data: Path | None) -> list[Path]:
    """The Ona CLI configurations that may be Qoqpit's own: files that hold contexts, never
    the person's own sign-in, the plugin's data folder first."""
    candidates = [data / CONFIGS[0]] if data is not None else []
    candidates += [path for pattern in CONFIGS[1:] for path in sorted(home.glob(pattern))]
    found: list[Path] = []
    for path in candidates:
        try:
            usable = path.is_file() and not personal(path) and bool(read_contexts(path)[0])
        except OSError:
            usable = False
        if usable and path not in found:
            found.append(path)
    return found[:FOUND]


def shown(path: Path, home: Path) -> str:
    """A path as the page shows it, under `~` where it is in the home folder."""
    return f"~/{path.relative_to(home)}" if path.is_relative_to(home) else str(path)


class Account:
    """The account settings, declared, and what their lists and check answer; `provider` is
    the running provider once the settings make one, `problem` why they make none."""

    def __init__(self, plugin: Plugin) -> None:
        self.plugin = plugin
        self.config = plugin.setting(CONFIG)
        self.context = plugin.setting(CONTEXT)
        self.host = plugin.setting(HOST)
        self.provider: Answering | None = None
        self.problem: str | None = None
        plugin.apply_at_once(self.config, self.context, self.host)
        offer(plugin, self)

    def values(self) -> tuple[str, str, str]:
        return (
            self.plugin.value(self.config),
            self.plugin.value(self.context),
            self.plugin.value(self.host),
        )

    async def configured(self, configure: "Callable[[str, str, str], Any]") -> Any:
        """What `configure` makes of the settings, off the event loop; None when they make
        nothing, and also when they are wrong, which `problem` then says."""
        try:
            return await anyio.to_thread.run_sync(configure, *self.values())
        except ValueError as error:
            self.problem = str(error)
            return None

    def configs(self) -> OfferedValues:
        home = Path.home()
        values = [OfferedValue(value="", label="None: Ona places are off")]
        values += (
            OfferedValue(value=str(path), label=shown(path, home))
            for path in found_configs(home, self.plugin.data)
        )
        return OfferedValues(values=values)

    def contexts(self) -> OfferedValues:
        config = self.plugin.value(self.config)
        if not config:
            return OfferedValues(
                values=[], reason="Choose an Ona configuration first.", unfinished=True
            )
        try:
            names, active = read_contexts(Path(config).expanduser())
        except OSError:
            return OfferedValues(values=[], reason=f"Qoqpit cannot read {config}.")
        first = f"Its active context: {active}" if active else "Its active context"
        return OfferedValues(
            values=[
                OfferedValue(value="", label=first),
                *(OfferedValue(value=name, label=name) for name in names),
            ]
        )

    def environments(self) -> OfferedValues:
        provider = self.provider
        own = (
            provider.own
            if provider is not None
            else os.environ.get("ONA_ENVIRONMENT_ID") or os.environ.get("GITPOD_ENVIRONMENT_ID")
        )
        listed = provider.environments if provider is not None else {}
        name = listed[own].metadata.name if own in listed else own
        first = f"Found by itself: {name}" if name else "Found by itself: not on Ona"
        values = [OfferedValue(value="", label=first)]
        for id, environment in sorted(listed.items(), key=lambda item: item[1].metadata.name):
            values.append(OfferedValue(value=id, label=environment.metadata.name or id))
        reason = None if provider is not None else self.problem
        return OfferedValues(values=values, reason=reason)

    async def check(self) -> CheckResult:
        if self.problem is not None:
            return CheckResult(ok=False, text=self.problem)
        if self.provider is None:
            return CheckResult(ok=False, text="Choose an Ona configuration first.")
        try:
            account = await self.provider.check_account()
        except LifecycleError as error:
            return CheckResult(ok=False, text=f"Ona does not answer: {error}")
        return CheckResult(
            ok=True, text=f"Ona answers: signed in as {account.name} in {account.org}."
        )


def offer(plugin: Plugin, account: Account) -> None:
    @plugin.method("configs")
    async def configs(_params: NoParams) -> OfferedValues:
        """The Ona CLI configurations found for Qoqpit, which Ona configuration is chosen
        from; first the empty value, which leaves Ona places off."""
        return await anyio.to_thread.run_sync(account.configs)

    @plugin.method("contexts")
    async def contexts(_params: NoParams) -> OfferedValues:
        """The contexts of the chosen Ona configuration, which Ona context is chosen from;
        first the empty value, which stands for the configuration's active context."""
        return await anyio.to_thread.run_sync(account.contexts)

    @plugin.method("environments")
    async def environments(_params: NoParams) -> OfferedValues:
        """The account's environments by name, which the kernel's Ona environment is chosen
        from; first the empty value, which stands for the one found by itself."""
        return account.environments()

    @plugin.method("check")
    async def check(_params: NoParams) -> CheckResult:
        """Whether Ona answers with the chosen configuration and context, and as whom."""
        return await account.check()
