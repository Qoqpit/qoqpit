"""Codex brought up to date by npm before it starts, its own update check then off."""

import json
import runpy
from collections.abc import Sequence

import pytest

from qoqpit.kernel.harnesses import LaunchRequest
from qoqpit.kernel.places import CommandResult
from tests.codex import FOLDER, CodexPlace, codex

pytestmark = pytest.mark.anyio
UPDATE = runpy.run_path(str(FOLDER / "update.py"))
CHECK_OFF = ["-c", "check_for_update_on_startup=false"]


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


class NpmPlace(CodexPlace):
    """A place whose Codex npm installed at `installed`, npm offering `newest`."""

    def __init__(self, installed: str, newest: str, *, npm: bool = True, fails: bool = False):
        super().__init__()
        self.answer = {"npm": npm, "installed": installed, "newest": newest}
        self.fails = fails

    async def run(
        self, command: Sequence[str], time_limit: float, folder: str | None = None
    ) -> CommandResult:
        if list(command[:3]) == ["python3", "-I", "-c"] and command[3] == UPDATE["FIND"]:
            self.runs.append((tuple(command), folder))
            return CommandResult(0, json.dumps(self.answer).encode(), b"", timed_out=False)
        if command[:3] == ["npm", "install", "-g"]:
            self.runs.append((tuple(command), folder))
            error = b"npm error code EACCES\n" if self.fails else b""
            return CommandResult(int(self.fails), b"", error, timed_out=False)
        return await super().run(command, time_limit, folder)

    def installs(self) -> list[str]:
        return [command[3] for command, _ in self.runs if command[:2] == ("npm", "install")]


async def launched(place: NpmPlace, said: list[str]) -> list[str]:
    async def tell(text: str) -> None:
        said.append(text)

    launch = await codex().launch(LaunchRequest("s1", "/work", tell=tell), place)
    return list(launch.command)


async def test_an_older_codex_is_updated_and_started_without_its_own_check() -> None:
    place, said = NpmPlace("0.157.1", "0.177.3"), list[str]()

    command = await launched(place, said)

    assert place.installs() == ["@openai/codex@0.177.3"]
    assert command == ["codex", "--no-daemon", *CHECK_OFF]
    assert said[0] == "Updating Codex from 0.157.1 to 0.177.3 before it starts."
    assert said[1].startswith("Codex was updated to 0.177.3 in ")


async def test_a_current_codex_starts_at_once_and_the_place_is_not_asked_again_soon() -> None:
    harness, place, said = codex(), NpmPlace("0.177.3", "0.177.3"), list[str]()

    for _ in range(2):
        launch = await harness.launch(LaunchRequest("s1", "/work"), place)
        assert list(launch.command) == ["codex", "--no-daemon", *CHECK_OFF]

    assert place.installs() == []
    assert said == []
    assert sum(command[:3] == ("python3", "-I", "-c") for command, _ in place.runs) == 1


async def test_a_failed_update_says_why_and_starts_the_codex_there_is() -> None:
    place, said = NpmPlace("0.157.1", "0.177.3", fails=True), list[str]()

    command = await launched(place, said)

    assert command == ["codex", "--no-daemon", *CHECK_OFF]
    assert said[1] == "Codex could not be updated (npm error code EACCES); it starts at 0.157.1."


@pytest.mark.parametrize(("npm", "newest"), [(False, "0.177.3"), (True, "0.178.0-alpha.1")])
async def test_codex_not_kept_by_npm_or_offered_no_release_is_left_alone(
    newest: str, *, npm: bool
) -> None:
    place, said = NpmPlace("0.157.1", newest, npm=npm), list[str]()

    command = await launched(place, said)

    assert place.installs() == []
    assert said == []
    assert command == ["codex", "--no-daemon", *(CHECK_OFF if npm else [])]
