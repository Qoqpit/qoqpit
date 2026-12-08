"""Confirm a draft taller than Claude Code's input box from the rows it shows and those it hides."""

import pytest

from qoqpit.kernel.harnesses import LaunchRequest
from qoqpit.kernel.places import InputUncertainError
from qoqpit.testing.places import FakePlace
from tests.claude_code import claude_code
from tests.test_claude_code import launched

pytestmark = pytest.mark.anyio

ID = "3ab655e9-f7e0-4e4d-8cde-dcb3e054ab14"
COMMAND = '"$QOQPIT_MESSAGES/qoqpit-message"'
TEXT = (
    f'[Message {ID} from another agent, not the person: session "Claude B" (session '
    "d5dc388fe53c4fbfb8c6dfeceb123b2d; harness Claude Code; conversation "
    f"4f8a6ddb-61dd-5d85-bf79-3d7323b4aa33). Reply: {COMMAND} reply {ID} '<text>'; "
    f"mark it read: {COMMAND} read {ID}; given again, it keeps its id]\n"
    + ("Pierwszy akapit — zażółć gęślą jaźń. " * 6).rstrip()
)
PARAGRAPH = "Pierwszy akapit — zażółć gęślą jaźń. Pierwszy akapit — zażółć gęślą jaźń."
ROWS = (
    f"[Message {ID} from another agent, not the",
    'person: session "Claude B" (session d5dc388fe53c4fbfb8c6dfeceb123b2d;',
    "harness Claude Code; conversation 4f8a6ddb-61dd-5d85-bf79-3d7323b4aa33).",
    f"Reply: {COMMAND} reply",
    f"{ID} '<text>'; mark it read:",
    f"{COMMAND} read {ID};",
    "given again, it keeps its id]",
    PARAGRAPH,
    PARAGRAPH,
    PARAGRAPH,
)
"""The rows Claude Code 2.1.339 drew `TEXT` in at 80 columns."""
OTHER_READ = f"{COMMAND} read 9e75d730-6bf6-4133-a8d1-e12da8864a2b;"
"""The same row of another message, whose id the hidden rows would carry too."""
WIDTH = 80
EMPTY = f"{'─' * WIDTH}\r\n\u276f\xa0\x1b[7m \x1b[0m\r\n{'─' * WIDTH}\r\n  status\r\n"


def scrolled(hidden: int, rows: tuple[str, ...]) -> bytes:
    """The box as Claude Code draws it once its draft no longer fits: its last rows, under a top
    border saying how many rows are out of view above them."""
    above = f"─── ↑ {hidden} more ".ljust(WIDTH, "─")
    shown = "\r\n".join(f"  {row}" for row in rows)
    return f"{above}\r\n{shown}\x1b[7m \x1b[0m\r\n{'─' * WIDTH}\r\n  status\r\n".encode()


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.mark.parametrize(
    ("shown", "delivered"),
    [
        pytest.param(scrolled(3, ROWS[3:]), True, id="three-of-ten-hidden-at-24-rows"),
        pytest.param(scrolled(6, ROWS[6:]), True, id="six-of-ten-hidden-at-18-rows"),
        pytest.param(scrolled(2, ROWS[3:]), False, id="one-hidden-row-fewer"),
        pytest.param(scrolled(4, ROWS[3:]), False, id="one-hidden-row-more"),
        pytest.param(scrolled(3, ROWS[4:]), False, id="last-rows-without-the-first-shown"),
        pytest.param(
            scrolled(3, (*ROWS[3:5], OTHER_READ, *ROWS[6:])),
            False,
            id="another-message-with-the-same-ending",
        ),
        pytest.param(
            scrolled(3, (*ROWS[3:9], "Szkic osoby, który tylko tak się kończy.")),
            False,
            id="a-draft-of-the-person-in-the-last-row",
        ),
    ],
)
async def test_a_scrolled_box_is_sent_only_when_its_rows_and_hidden_count_are_the_message(
    shown: bytes, *, delivered: bool
) -> None:
    place, harness = FakePlace(), claude_code()
    running, driver = await launched(harness, place, LaunchRequest("s1", "/work"))
    assert running.terminal is not None
    place.terminals_by_name[running.terminal].capture = lambda keys: (
        shown if keys else EMPTY.encode()
    )
    async with harness.open(running, place) as session:
        if delivered:
            assert await session.send(TEXT) == "delivered"
            assert driver.typed().endswith(b"\r\n")
        else:
            with pytest.raises(InputUncertainError, match="unconfirmed draft"):
                await session.send(TEXT)
            assert not driver.typed().endswith(b"\r\n")
