"""Every implementation of a kind of agent runs the same contract suite."""

from pathlib import Path

import anyio
import pytest

from qoqpit.kernel.agent_kinds import AGENT_KINDS, AgentKind, MarkdownAgentKind
from qoqpit.kernel.core import Kernel
from qoqpit.kernel.plugins import BUILT_IN
from qoqpit.testing.agent_kinds import AgentKindContract, FakeAgentKind
from tests.plugin_folders import write_guide_examples

BASIC_AGENTS = BUILT_IN / "basic-agents" / "agents"


class TestFakeAgentKind(AgentKindContract):
    @pytest.fixture
    def kind(self) -> AgentKind:
        return FakeAgentKind()


class TestMarkdownAgentKind(AgentKindContract):
    @pytest.fixture
    def kind(self, tmp_path: Path) -> AgentKind:
        path = tmp_path / "reviewer.md"
        path.write_text("---\nname: Reviewer\n---\nReview the change.\n")
        return MarkdownAgentKind.read(path)


class TestTheHelpfulAssistant(AgentKindContract):
    """The built-in kind with reference material, the example of an application's role."""

    @pytest.fixture
    def kind(self) -> AgentKind:
        return MarkdownAgentKind.read(BASIC_AGENTS / "helpful-assistant" / "AGENT.md")


class TestTheGuidesPythonAgentKind(AgentKindContract):
    """A second real implementation, made by following only docs/plugins.md."""

    @pytest.fixture
    def kind(self, tmp_path: Path) -> AgentKind:
        write_guide_examples(tmp_path / "plugins")
        kernel = Kernel(tmp_path)
        anyio.run(kernel.start)
        return kernel.contributions.of(AGENT_KINDS)["standup"].implementation
