"""The contract tests of a harness that copies conversations (`CopyingHarness`), part of the
harness suite; a harness that makes no copies skips them."""

from collections.abc import Callable
from typing import Any
from uuid import uuid4

import pytest

from qoqpit.kernel.harness_copies import ConversationCopy, CopyingHarness
from qoqpit.kernel.harnesses import Harness, LaunchRequest, Running
from qoqpit.kernel.places import Place

ORIGINAL = "0b6f7d4e-6a35-4f1c-9a52-3f0d1c2b4a59"
NOTE = 'This conversation is a side chat: a copy of the conversation of the session "Plan".'
Drive = Callable[[Running], Any]


class HarnessCopiesContract:
    def copying(self, harness: Harness) -> CopyingHarness:
        if not isinstance(harness, CopyingHarness):
            pytest.skip("the harness makes no copies of conversations")
        return harness

    @pytest.mark.anyio
    async def test_a_copy_starts_in_a_conversation_of_its_own_and_is_told_what_it_is(
        self, harness: Harness, place: Place, drive: Drive
    ) -> None:
        copying = self.copying(harness)
        request = LaunchRequest("copy", "/work/copy", instructions="Be brief.")

        copied = await copying.copy(request, ConversationCopy(ORIGINAL, NOTE), place)

        launch = copied.launch
        assert launch.folder == request.folder
        assert launch.conversation != ORIGINAL
        assert any(ORIGINAL in word for word in launch.command)
        if copied.told:
            spec = launch.terminal("copy")
            terminal = await place.start(spec) if harness.capabilities.terminal else None
            running = Running("copy", launch, terminal.name if terminal else None)
            async with harness.open(running, place):
                instructions = await drive(running).instructions()
            assert "Be brief." in instructions
            assert NOTE in instructions

    @pytest.mark.anyio
    async def test_a_copy_is_resumed_in_its_own_conversation_never_the_original(
        self, harness: Harness, place: Place
    ) -> None:
        copying = self.copying(harness)
        made = str(uuid4())
        request = LaunchRequest("copy", "/work/copy", resume=made)

        copied = await copying.copy(request, ConversationCopy(ORIGINAL, NOTE), place)

        assert copied.launch.conversation in (made, None)
        assert any(made in word for word in copied.launch.command)
        assert not any(ORIGINAL in word for word in copied.launch.command)
