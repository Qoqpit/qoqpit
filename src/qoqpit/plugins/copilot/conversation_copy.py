"""How GitHub Copilot starts a session in a copy of a conversation (`CopyingHarness`).
Copilot has no option that continues a copy in a new process (its `/fork` turns the
terminal it is typed in to the copy), so the copy is made as `/fork` makes it: the
conversation's folder under a new id, which the wrapper (`launch.py`) makes in the terminal
before Copilot resumes it, so that it is made in the account Copilot runs in; the original's
folder is only read. Copilot has no system prompt option either, so the note goes into the
session's instructions, which every launch of the copy loads again. The copy of a side chat
or fork that fails is removed with its folder, and a folder the wrapper was making
(`DiscardingHarness`, through the plugin's native layout)."""

from dataclasses import replace
from uuid import UUID, uuid4

import qoqpit.plugin_api as api

COPY_OF = "--qoqpit-copy-of="
"""The wrapper's own first option: the conversation the new one is made a copy of."""


async def copy(
    harness: api.Harness, request: api.LaunchRequest, copy: api.ConversationCopy, place: api.Place
) -> api.CopyLaunch:
    try:
        original = str(UUID(copy.conversation))
    except ValueError:
        raise ValueError(f"GitHub Copilot cannot copy {copy.conversation!r}") from None
    instructions = "\n\n".join(part for part in (request.instructions, copy.note) if part)
    told = replace(request, instructions=instructions)
    if request.resume is not None:
        return api.CopyLaunch(await harness.launch(told, place), told=True)
    made = str(uuid4())
    launch = await harness.launch(replace(told, resume=made), place)
    command = list(launch.command)
    at = command.index(made) + 1
    command[at:at] = [COPY_OF + original]
    return api.CopyLaunch(replace(launch, command=command), told=True)
