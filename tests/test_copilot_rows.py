"""Recognise a message in Copilot's input box however Copilot draws it."""

import pytest

from qoqpit.kernel.harnesses import HarnessError, LaunchRequest, Running
from qoqpit.testing.harness_events import offer
from tests.test_copilot import CopilotPlace, load_harness

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("copilot_cli")]


@pytest.mark.parametrize(
    ("text", "delivered"),
    [
        ("Ostatni wiersz wypełnia pole do końca: zażółć gęślą jaźń, a kursor schodzi!", True),
        ("Ten wiersz kończy się kolumnę przed brzegiem pola: zażółć gęślą jaźń; stop", False),
    ],
)
async def test_the_cursor_row_after_a_full_last_row_is_not_part_of_the_draft(
    text: str, *, delivered: bool
) -> None:
    copilot_harness = await load_harness()
    place = CopilotPlace()
    place.replacement = f"{text}\n"
    launch = await copilot_harness.launch(LaunchRequest("one", "/work"), place)
    await place.start(launch.terminal("one"))
    async with copilot_harness.open(Running("one", launch, "one"), place) as session:
        if delivered:
            assert await offer(session, text) == "delivered"
        else:
            with pytest.raises(HarnessError, match="Review or clear"):
                await session.send(text)


async def test_a_collapsed_paste_showing_its_own_line_count_is_sent() -> None:
    copilot_harness = await load_harness()
    text = "\n".join(f"line {index}" for index in range(13))
    place = CopilotPlace()
    place.replacement = "[Paste #1 - 13 lines]"
    launch = await copilot_harness.launch(LaunchRequest("one", "/work"), place)
    await place.start(launch.terminal("one"))
    async with copilot_harness.open(Running("one", launch, "one"), place) as session:
        assert await offer(session, text) == "delivered"
        assert await place.drivers["one"].received() == [text]
