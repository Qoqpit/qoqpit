"""The contract tests every kind of agent passes, and a fake kind of agent.

An implementation runs the suite by naming itself in a subclass:

    class TestMyAgentKind(AgentKindContract):
        @pytest.fixture
        def kind(self) -> AgentKind:
            return MyAgentKind()

The suite knows only the contract: `AgentKind` and the kernel's public API.
"""

from dataclasses import dataclass

import pytest

from qoqpit.kernel.agent_kinds import AGENT_KINDS, ID, AgentKind
from qoqpit.kernel.core import Kernel


@dataclass(frozen=True)
class FakeAgentKind:
    id: str = "fake"
    name: str = "Fake"
    description: str = "Does what it is told, for tests."
    text: str = "Do what you are told.\n"

    async def instructions(self) -> str:
        return self.text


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

    def test_its_description_is_one_line(self, kind: AgentKind) -> None:
        assert "\n" not in kind.description

    @pytest.mark.anyio
    async def test_its_instructions_are_text_and_the_same_every_time(self, kind: AgentKind) -> None:
        first = await kind.instructions()

        assert isinstance(first, str)
        assert first.strip()
        assert await kind.instructions() == first

    @pytest.mark.anyio
    async def test_the_public_api_shows_it_once_contributed(self, kind: AgentKind) -> None:
        kernel = Kernel()
        kernel.contributions.add(AGENT_KINDS, "contract", kind)

        listed = await kernel.call("kernel.agentKinds.list")
        instructions = await kernel.call("kernel.agentKinds.instructions", {"id": kind.id})

        assert {
            "id": kind.id,
            "name": kind.name,
            "description": kind.description,
            "plugin": "contract",
        } in listed["agentKinds"]
        assert instructions == {"text": await kind.instructions()}
