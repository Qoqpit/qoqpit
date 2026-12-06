"""Read the Ona CLI control plane with the provider's dedicated identity."""

import re
import runpy
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import cast

import anyio
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError

from qoqpit.plugin_api import LifecycleError, Phase

ID = cast("str", runpy.run_path(str(Path(__file__).with_name("configure.py")))["ID"])
refusals = runpy.run_path(str(Path(__file__).with_name("create_refusal.py")))
create_refusal = cast("Callable[[Path, str, int], LifecycleError]", refusals["create_refusal"])
command_quota = cast("Callable[[str], LifecycleError | None]", refusals["command_quota"])
commands = runpy.run_path(str(Path(__file__).with_name("commands.py")))
run_command = cast(
    "Callable[[tuple[str, ...], Sequence[str], Mapping[str, str], str], "
    "Awaitable[tuple[str, str, int]]]",
    commands["run"],
)
read_phase = cast(
    "Callable[[str, str, list[str]], Phase]",
    runpy.run_path(str(Path(__file__).with_name("phase.py")))["phase"],
)


class OnaModel(BaseModel):
    model_config = ConfigDict(extra="ignore", loc_by_alias=False)


class Identity(OnaModel):
    name: str
    id: str = Field(min_length=1)
    org: str
    organization: str = Field(alias="organizationId", min_length=1)
    host: str = Field(min_length=1)

    @property
    def key(self) -> tuple[str, str, str]:
        return self.host, self.organization, self.id


class Metadata(OnaModel):
    name: str = ""
    created: datetime | None = Field(default=None, alias="createdAt")
    started: datetime | None = Field(default=None, alias="lastStartedAt")


class Status(OnaModel):
    phase: str
    failure: list[str] = Field(default_factory=list, alias="failureMessage")


class Spec(OnaModel):
    desired: str = Field(default="", alias="desiredPhase")


class Environment(OnaModel):
    id: str = Field(pattern=f"^{ID}$")
    metadata: Metadata = Field(default_factory=Metadata)
    status: Status
    spec: Spec = Field(default_factory=Spec)

    @property
    def observed(self) -> str:
        return self.status.phase.removeprefix("ENVIRONMENT_PHASE_")

    @property
    def desired(self) -> str:
        return self.spec.desired.removeprefix("ENVIRONMENT_PHASE_")

    def phase(self) -> Phase:
        return read_phase(self.desired, self.observed, self.status.failure)


class OnaCommandError(LifecycleError):
    def __init__(self, action: str, stderr: str) -> None:
        super().__init__(
            f"Ona could not {action}. Verify the dedicated Ona configuration and permissions."
        )
        self.missing = bool(
            re.search(r"\bnot_found:\s*environment not found\b", stderr, re.IGNORECASE)
        )
        self.quota = command_quota(stderr)


@dataclass(frozen=True)
class Ona:
    base: tuple[str, ...]
    data: Path
    environment: Mapping[str, str]

    async def run(self, args: Sequence[str], action: str, *, logs: bool = False) -> str:
        stdout, stderr, status = await run_command(self.base, args, self.environment, action)
        if status:
            if tuple(args[:2]) == ("environment", "create"):
                raise await anyio.to_thread.run_sync(create_refusal, self.data, stderr, status)
            raise OnaCommandError(action, stderr)
        return stdout + "\n" + stderr if logs else stdout

    async def identity(self) -> Identity:
        try:
            identities = TypeAdapter(list[Identity]).validate_json(
                await self.run(("whoami", "-o", "json"), "read its account")
            )
            (identity,) = identities
        except ValueError:
            raise LifecycleError("Ona did not identify one account and organization") from None
        return identity

    async def environments(self) -> list[Environment]:
        result = await self.run(("environment", "list", "-o", "json"), "list environments")
        try:
            return TypeAdapter(list[Environment]).validate_json(result)
        except ValidationError:
            raise LifecycleError("Ona returned an invalid environment list") from None

    async def environment_by_id(self, id: str) -> Environment | None:
        try:
            result = await self.run(
                ("environment", "get", id, "-o", "json"), "read the environment"
            )
            (entry,) = TypeAdapter(list[Environment]).validate_json(result)
        except OnaCommandError as error:
            if error.missing:
                return None
            raise
        except ValueError:
            raise LifecycleError("Ona returned invalid environment details") from None
        if entry.id != id:
            raise LifecycleError("Ona returned a different environment ID")
        return entry
