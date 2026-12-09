"""Contract cases specific to the built-in harnesses."""

import pytest

from qoqpit.kernel.event_images import EventImage
from qoqpit.kernel.harnesses import Harness
from qoqpit.kernel.places import Place
from qoqpit.testing.fake_harness import Calls, Finishes, Returns, Says, Takes
from qoqpit.testing.harness_events import take, until
from qoqpit.testing.harnesses import Drive, HarnessContract, usage

LOOK = "What is wrong in this screenshot?"
SENT = EventImage("image/png", b"\x89PNG\r\n\x1a\n" + b"sent" * 8)
SEEN = EventImage("image/jpeg", b"\xff\xd8\xff\xe0" + b"seen" * 8)


class BuiltInHarnessContract(HarnessContract):
    @pytest.fixture(
        params=[
            pytest.param("Which test: the first or the second?", id="plain"),
            pytest.param("„Który test?”", id="closing-quote"),
            pytest.param("[Który test?]", id="closing-bracket"),
        ],
    )
    def final_question(self, request: pytest.FixtureRequest) -> str:
        return str(request.param)

    @pytest.mark.anyio
    async def test_the_pictures_the_person_sent_and_a_tool_gave_the_agent_read_back(
        self, harness: Harness, place: Place, drive: Drive
    ) -> None:
        async with self.started(harness, place, drive) as (session, driver):
            events = session.events()
            assert await session.send(LOOK) == "delivered"
            await driver.play(Takes(LOOK, images=(SENT,)))
            await until(session, "working")
            await driver.play(
                Calls("view", '{"path": "chart.jpg"}', "c1", usage("r1")),
                Returns("c1", "Viewed chart.jpg", images=(SEEN,)),
                Says("The build time doubled.", usage("r2")),
                Finishes(),
            )
            got = await take(events, 4)

        assert [(event.kind, event.images) for event in got] == [
            ("person", (SENT,)),
            ("tool-call", ()),
            ("tool-result", (SEEN,)),
            ("assistant", ()),
        ]
