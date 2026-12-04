"""The public API of kinds of agents: `kernel.agentKinds.*` and their event."""

from qoqpit.kernel.agent_kind_list import AgentKindInfo, AgentKindList, AgentKinds
from qoqpit.kernel.agent_kinds import version
from qoqpit.kernel.api.table import ApiModel, Namespace, NoParams


class AgentKindId(ApiModel):
    id: str


class Instructions(ApiModel):
    text: str


class AgentKindDetail(AgentKindInfo):
    instructions: str | None
    """The instructions a session of the kind starts with; None when it failed."""
    files: list[str]
    """The paths of its reference material, relative to its folder."""
    version: str | None
    """The version of its instructions and reference material, which a session keeps."""


def declare(kernel: Namespace, kinds: AgentKinds) -> None:
    kernel.topic(
        "agentKinds.changed",
        AgentKindList,
        "The kinds of agents changed: a plugin gave or withdrew one, or a file of the "
        "person's own kinds was added, changed or removed. Carries the whole list.",
    )

    @kernel.method("agentKinds.list")
    async def list_agent_kinds(_params: NoParams) -> AgentKindList:
        """Every kind of agent, the plugins' and the person's own, failed ones with why."""
        return AgentKindList(agent_kinds=[entry.info for entry in await kinds.refresh()])

    @kernel.method("agentKinds.get")
    async def get(params: AgentKindId) -> AgentKindDetail:
        """One kind of agent, with its instructions and its reference material's paths."""
        entry = await kinds.entry(params.id)
        fields = entry.info.model_dump()
        if entry.kind is None:
            return AgentKindDetail(**fields, instructions=None, files=[], version=None)
        instructions, files = await entry.kind.instructions(), await entry.kind.files()
        return AgentKindDetail(
            **fields,
            instructions=instructions,
            files=sorted(files),
            version=version(instructions, files),
        )

    @kernel.method("agentKinds.instructions")
    async def instructions(params: AgentKindId) -> Instructions:
        """The instructions a session of a kind of agent starts with."""
        return Instructions(text=await (await kinds.ready(params.id)).instructions())
