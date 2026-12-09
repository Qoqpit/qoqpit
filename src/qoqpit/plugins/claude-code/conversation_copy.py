"""How Claude Code starts a session in a copy of a conversation (`CopyingHarness`): it
resumes the original with `--fork-session`, under the id the plugin gives a new session
(`--session-id`), so that Claude Code writes the copy to a transcript of its own and leaves
the original's as it is. Claude Code sends a resumed conversation's recorded system prompt
and drops one appended at the launch unless `--system-prompt-snapshot off` is given, so the
copy is launched with it and with its note after its instructions, and so is every resume
of the copy. Claude Code resumes only a conversation of the folder it runs in, so the copy
starts in the original's folder (`FolderBound`): it offers no fork into a new worktree. The
copy of a side chat or fork that fails is removed as its transcript (`DiscardingHarness`,
through the plugin's native layout)."""

from dataclasses import replace
from uuid import UUID

import qoqpit.plugin_api as api

SNAPSHOT_OFF = ("--system-prompt-snapshot", "off")


async def copy(
    harness: api.Harness, request: api.LaunchRequest, copy: api.ConversationCopy, place: api.Place
) -> api.CopyLaunch:
    try:
        original = str(UUID(copy.conversation))
    except ValueError:
        raise ValueError(f"Claude Code cannot copy {copy.conversation!r}") from None
    instructions = "\n\n".join(part for part in (request.instructions, copy.note) if part)
    launch = await harness.launch(replace(request, instructions=instructions), place)
    command = [*launch.command, *SNAPSHOT_OFF]
    if request.resume is None:
        at = command.index("--session-id")
        command[at:at] = ["--resume", original, "--fork-session"]
    return api.CopyLaunch(replace(launch, command=command), told=True)
