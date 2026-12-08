"""The contract tests every kind of agent passes, and a fake kind of agent.

An implementation runs the suite by naming itself in a subclass:

    class TestMyAgentKind(AgentKindContract):
        @pytest.fixture
        def kind(self) -> AgentKind:
            return MyAgentKind()

The suite knows only the contract: `AgentKind` and the kernel's public API.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import PurePosixPath

import pytest

from qoqpit.kernel.agent_kinds import AGENT_KINDS, ID, AgentKind, AgentKindIcon, version
from qoqpit.kernel.core import Kernel


@dataclass(frozen=True)
class FakeAgentKind:
    id: str = "fake"
    name: str = "Fake"
    description: str = "Does what it is told, for tests."
    use: str = "When a test needs a kind of agent."
    harness: str | None = None
    text: str = "Do what you are told.\n"
    reference: Mapping[str, bytes] = field(default_factory=lambda: {"notes/rules.md": b"Be brief."})

    async def instructions(self) -> str:
        return self.text

    async def files(self) -> Mapping[str, bytes]:
        return self.reference


class AgentKindContract:
    @pytest.fixture
    def kind(self) -> AgentKind:
        raise NotImplementedError("a subclass names the implementation in this fixture")

    @pytest.fixture
    def anyio_backend(self) -> str:
        return "asyncio"

    def test_follows_the_protocol(self, kind: AgentKind) -> None:
        assert isinstance(kind, AgentKind)

    def test_its_id_is_lowercase_letters_digits_and_dashes(self, kind: AgentKind) -> None:
        assert ID.fullmatch(kind.id)

    def test_its_name_is_one_line(self, kind: AgentKind) -> None:
        assert kind.name.strip()
        assert "\n" not in kind.name

    def test_its_description_and_use_are_one_line(self, kind: AgentKind) -> None:
        assert "\n" not in kind.description
        assert "\n" not in kind.use

    def test_its_harness_is_an_id_or_none(self, kind: AgentKind) -> None:
        assert kind.harness is None or ID.fullmatch(kind.harness)

    @pytest.mark.anyio
    async def test_its_instructions_are_text_and_the_same_every_time(self, kind: AgentKind) -> None:
        first = await kind.instructions()

        assert isinstance(first, str)
        assert first.strip()
        assert await kind.instructions() == first

    @pytest.mark.anyio
    async def test_its_files_are_inside_its_folder_and_the_same_every_time(
        self, kind: AgentKind
    ) -> None:
        files = dict(await kind.files())

        for name, data in files.items():
            path = PurePosixPath(name)
            assert isinstance(data, bytes)
            assert path.parts
            assert not path.is_absolute()
            assert ".." not in path.parts
        assert dict(await kind.files()) == files

    @pytest.mark.anyio
    async def test_the_public_api_shows_it_once_contributed(self, kind: AgentKind) -> None:
        kernel = Kernel()
        kernel.contributions.add(AGENT_KINDS, "contract", kind)

        listed = await kernel.call("kernel.agentKinds.list")
        detail = await kernel.call("kernel.agentKinds.get", {"id": kind.id})
        instructions = await kernel.call("kernel.agentKinds.instructions", {"id": kind.id})

        info = {
            "id": kind.id,
            "name": kind.name,
            "description": kind.description,
            "use": kind.use,
            "harness": kind.harness,
            "plugin": "contract",
            "file": None,
            "state": "ready",
            "reason": None,
        }
        icon = kind.icon if isinstance(kind, AgentKindIcon) else None
        if icon is not None:
            assert ID.fullmatch(icon)
            info["icon"] = icon
        text, files = await kind.instructions(), await kind.files()
        assert info in listed["agentKinds"]
        assert detail == info | {
            "instructions": text,
            "files": sorted(files),
            "version": version(text, files),
        }
        assert instructions == {"text": text}
