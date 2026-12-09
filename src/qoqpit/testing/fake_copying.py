"""A fake harness that copies its conversations (`CopyingHarness`), for side chats' tests.

A copy is a new fake session whose conversation starts with every event of the original
so far, in a conversation of its own, `copy-<session>`; the original goes on as it was.
With `told`, the copy is told its note in its instructions, as a harness that carries
instructions on every launch tells it; without, the kernel tells it in its first message.
`copies` holds what each copy was asked, in order.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import replace
from typing import Any

from qoqpit.kernel.harness_copies import ConversationCopy, CopyLaunch
from qoqpit.kernel.harnesses import LaunchRequest, Running
from qoqpit.kernel.places import Place
from qoqpit.testing.fake_harness import FakeHarness, FakeSession

COPY_OF = "FAKE_COPY_OF"


class CopyingFakeHarness(FakeHarness):
    def __init__(self, *args: Any, told: bool = True, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.told = told
        self.copies: list[tuple[LaunchRequest, ConversationCopy]] = []

    async def copy(
        self, request: LaunchRequest, copy: ConversationCopy, place: Place
    ) -> CopyLaunch:
        self.copies.append((request, copy))
        if self.told:
            joined = "\n\n".join(part for part in (request.instructions, copy.note) if part)
            request = replace(request, instructions=joined)
        launch = await self.launch(request, place)
        if request.resume is None:
            conversation = f"copy-{request.session}"
            command = [*launch.command, "--copy-of", copy.conversation]
            environment = {**launch.environment, COPY_OF: copy.conversation}
            launch = replace(
                launch, command=command, environment=environment, conversation=conversation
            )
        return CopyLaunch(launch, told=self.told)

    @asynccontextmanager
    async def open(self, running: Running, place: Place) -> AsyncIterator[FakeSession]:
        source = running.launch.environment.get(COPY_OF)
        if source is not None and running.session not in self.sessions:
            sessions = self.sessions.values()
            original = next((s for s in sessions if s.conversation_id == source), None)
            conversation = running.launch.conversation or f"copy-{running.session}"
            history = [] if original is None else original.history
            copied = FakeSession(running.session, conversation, self._answer, history)
            self.sessions[running.session] = copied
            self.launches[running.session] = running.launch
        async with super().open(running, place) as session:
            yield session
