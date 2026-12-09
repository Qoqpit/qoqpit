"""How Codex starts a session in a copy of a conversation (`CopyingHarness`): `codex fork`
with the options a new session starts with, which writes the copy to a rollout of its own
and leaves the original's as it is; the plugin finds the copy's rollout as it finds a new
session's. Codex takes the forked conversation's recorded instructions and none given with
the fork, so the copy is told its note in its first message, which the kernel gives it and
every later resume of the copy carries. The copy of a side chat or fork that fails is removed
as its rollout (`DiscardingHarness`, through the plugin's native layout)."""

from dataclasses import replace

import qoqpit.plugin_api as api


async def copy(
    harness: api.Harness, request: api.LaunchRequest, copy: api.ConversationCopy, place: api.Place
) -> api.CopyLaunch:
    if not copy.conversation.strip() or copy.conversation.startswith("-"):
        raise ValueError(f"Codex cannot copy {copy.conversation!r}")
    launch = await harness.launch(request, place)
    if request.resume is not None:
        return api.CopyLaunch(launch, told=True)
    command = [launch.command[0], "fork", *launch.command[1:], copy.conversation]
    return api.CopyLaunch(replace(launch, command=command, conversation=None), told=False)
