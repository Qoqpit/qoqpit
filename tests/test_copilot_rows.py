"""Recognise a message in Copilot's input box however Copilot draws it."""

import pytest

from qoqpit.kernel.harnesses import HarnessError, LaunchRequest, Running
from qoqpit.testing.harness_events import offer
from tests.copilot_stand_in import wrapped
from tests.test_copilot import CopilotPlace, load_harness

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("copilot_cli")]
WORDS = " ".join(f"sample {index:03d}" for index in range(60))
TALL = f"Why does the build fail? {WORDS}\n\nKeep the answer short. {WORDS[:274]} The end."
"""A message of three lines that Copilot draws in 80 columns as more rows than its box
shows; the box at 24 rows starts inside the first line."""


def box(text: str, rows: int) -> str:
    """The last `rows` rows Copilot draws `text` in, five columns narrower than 80."""
    return "\n".join([row for line in text.split("\n") for row in wrapped(line, 75)][-rows:])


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


@pytest.mark.parametrize(
    ("shown", "delivered"),
    [
        (box(TALL, 10), True),
        (box(TALL, 9), False),
        (box(TALL.replace("The end.", "The end!"), 10), False),
        (box(TALL.replace("short", "brief"), 10), False),
    ],
    ids=["its-last-rows", "a-box-not-full", "another-end", "another-row"],
)
async def test_a_message_taller_than_the_box_is_sent_once_from_its_last_rows(
    shown: str, *, delivered: bool
) -> None:
    copilot_harness = await load_harness()
    place = CopilotPlace()
    place.replacement = shown
    launch = await copilot_harness.launch(LaunchRequest("one", "/work"), place)
    await place.start(launch.terminal("one"))
    async with copilot_harness.open(Running("one", launch, "one"), place) as session:
        if delivered:
            assert await offer(session, TALL) == "delivered"
        else:
            with pytest.raises(HarnessError, match="Review or clear"):
                await session.send(TALL)
        assert await place.drivers["one"].received() == [TALL]
        assert place.typed["one"].count(b"\r") == int(delivered)
