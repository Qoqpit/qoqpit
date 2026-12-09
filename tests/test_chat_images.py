"""The pictures of a conversation: those an event holds, kept by the kernel beside the
conversation, and the image files the conversation names, read on the session's place by
the rule its files are read by, on the local place and on one that runs as another
computer; anything else refused with the reason."""

import base64
import struct
import zlib
from pathlib import Path
from typing import Any

import anyio
import pytest

from qoqpit.kernel import chat_images, chat_pictures
from qoqpit.kernel.chat_images import dimensions
from qoqpit.kernel.core import Kernel
from qoqpit.kernel.event_images import EventImage, addressed_image, event_image
from qoqpit.kernel.places import PlaceState
from qoqpit.kernel.session_files import FILES
from qoqpit.testing.fake_harness import Calls, FakeHarness, Returns, Says, Takes
from tests.chats import chat, usage
from tests.places import own_tmux
from tests.sessions import create, refusal
from tests.sessions import running as running_fake
from tests.test_session_files import ProcessPlace
from tests.test_sessions_local import running

pytestmark = pytest.mark.anyio

IMAGE = "kernel.sessions.chat.image"
NOT_NAMED = "the conversation does not name this file"
OUTSIDE = "the file is outside the session's folder"


def png(width: int, height: int) -> bytes:
    """A PNG of one grey pixel's row per line, `width` by `height`."""

    def chunk(kind: bytes, data: bytes) -> bytes:
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    header = struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0)
    rows = zlib.compress(b"".join(b"\x00" + b"\x80" * width for _ in range(height)))
    return (
        b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", rows) + chunk(b"IEND", b"")
    )


CHART = png(12, 6)
SHOT = png(3, 2)


async def reason(kernel: Kernel, params: dict[str, Any]) -> str:
    found: str = (await refusal(kernel, IMAGE, params)).data["reason"]
    return found


async def picture(kernel: Kernel, params: dict[str, Any]) -> dict[str, Any]:
    found: dict[str, Any] = await kernel.call(IMAGE, params)
    return found


def test_a_picture_is_read_from_its_base64_or_its_data_address_and_measured() -> None:
    encoded = base64.b64encode(CHART).decode()
    assert event_image("image/png", encoded) == EventImage("image/png", CHART)
    assert addressed_image(f"data:image/png;base64,{encoded}") == EventImage("image/png", CHART)
    assert event_image("image/tiff", encoded) is None
    assert event_image("image/png", "not base64!") is None
    assert addressed_image("https://example.com/chart.png") is None
    gif = b"GIF89a" + struct.pack("<HH", 40, 30) + b"\x00" * 8
    jpeg = b"\xff\xd8\xff\xe0" + struct.pack(">H", 4) + b"\x00\x00"
    jpeg += b"\xff\xc0" + struct.pack(">HBHH", 11, 8, 480, 640) + b"\x03"
    webp = b"RIFF" + b"\x00" * 4 + b"WEBPVP8X" + b"\x00" * 8 + (99).to_bytes(3, "little")
    webp += (49).to_bytes(3, "little")
    measured = [dimensions(each) for each in (CHART, gif, jpeg, webp, b"\x89PNG", b"text")]
    assert measured == [(12, 6), (40, 30), (640, 480), (100, 50), None, None]


async def test_the_pictures_an_event_holds_are_kept_beside_the_conversation_and_served(
    tmp_path: Path,
) -> None:
    harness = FakeHarness()
    async with running_fake(tmp_path, harness, ProcessPlace()) as kernel:
        session = await create(kernel)
        id = session["id"]
        agent = harness.session(id)
        sent = EventImage("image/png", SHOT)
        agent.play(
            Takes("What is wrong here? [Image #1]", images=(sent,)),
            Calls("Read", '{"file_path": "/work/chart.png"}', "c1", usage("r1")),
            Returns("c1", "", images=(EventImage("image/png", CHART),)),
        )
        await anyio.wait_all_tasks_blocked()
        person, tool = (await chat(kernel, id))["events"]
        assert person["images"] == [
            {
                "mime": "image/png",
                "size": len(SHOT),
                "width": 3,
                "height": 2,
                "digest": chat_images.shown([sent])[0].digest,
            }
        ]
        assert [(image["width"], image["height"]) for image in tool["images"]] == [(12, 6)]
        shown = await picture(kernel, {"id": id, "event": tool["id"], "index": 0})
        assert (shown["mime"], shown["large"], base64.b64decode(shown["data"])) == (
            "image/png",
            False,
            CHART,
        )
        kept = tmp_path / "chats" / f"{id}.images" / tool["images"][0]["digest"]
        assert kept.read_bytes() == CHART
        missing = {"id": id, "event": tool["id"], "index": 1}
        assert await reason(kernel, missing) == "the conversation holds no such picture"
        both = {"id": id, "event": tool["id"], "path": "chart.png"}
        assert (await refusal(kernel, IMAGE, both)).code != 0

    async with running_fake(tmp_path, harness, ProcessPlace()) as kernel:
        again = await picture(kernel, {"id": id, "event": person["id"], "index": 0})
        assert base64.b64decode(again["data"]) == SHOT
        await kernel.call("kernel.sessions.end", {"id": id})
        await kernel.call("kernel.sessions.remove", {"id": id})
        assert not kept.parent.exists()


async def test_a_picture_too_large_is_named_and_not_kept(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(chat_images, "IMAGE_LIMIT", len(CHART) - 1)
    harness = FakeHarness()
    async with running_fake(None, harness, ProcessPlace()) as kernel:
        session = await create(kernel)
        harness.session(session["id"]).play(Takes("Look", images=(EventImage("image/png", CHART),)))
        await anyio.wait_all_tasks_blocked()
        (person,) = (await chat(kernel, session["id"]))["events"]
        assert person["images"][0]["large"] is True
        shown = await picture(kernel, {"id": session["id"], "event": person["id"], "index": 0})
        assert (shown["size"], shown["large"], shown["data"]) == (len(CHART), True, None)


async def project(folder: Path) -> Path:
    work = folder / "work"
    (work / "charts").mkdir(parents=True)
    (work / "charts" / "build time.png").write_bytes(CHART)
    (work / "charts" / "notes.png").write_text("not a picture\n")
    (work / "charts" / "big.png").write_bytes(CHART)
    (work / "unnamed.png").write_bytes(CHART)
    (folder / "secret.png").write_bytes(CHART)
    (work / "away.png").symlink_to(folder / "secret.png")
    return work


async def check_serving(
    kernel: Kernel, harness: FakeHarness, work: Path, monkeypatch: pytest.MonkeyPatch, place: str
) -> str:
    session = await create(kernel, folder=str(work), place=place)
    id: str = session["id"]
    answer = (
        "Drew ![Build time](charts/build%20time.png), see `charts/notes.png` and "
        f"`{work}/charts/big.png`; the old one was `charts/gone.png`, kept at "
        f"`{work.parent}/secret.png` and `away.png`."
    )
    harness.session(id).play(Takes("Draw it."), Says(answer, usage("r1")))
    await anyio.wait_all_tasks_blocked()
    shown = await picture(kernel, {"id": id, "path": "charts/build time.png"})
    assert (shown["mime"], base64.b64decode(shown["data"])) == ("image/png", CHART)
    absolute = await picture(kernel, {"id": id, "path": f"{work}/charts/big.png"})
    assert absolute["size"] == len(CHART)
    assert await reason(kernel, {"id": id, "path": "unnamed.png"}) == NOT_NAMED
    assert (
        await reason(kernel, {"id": id, "path": "charts/notes.png"}) == "the file is not an image"
    )
    gone = await reason(kernel, {"id": id, "path": "charts/gone.png"})
    assert gone == "there is no such file in the session's folder"
    assert await reason(kernel, {"id": id, "path": f"{work.parent}/secret.png"}) == OUTSIDE
    linked = await reason(kernel, {"id": id, "path": "away.png"})
    assert linked == "the path is outside the session's folder"
    monkeypatch.setattr(chat_pictures, "IMAGE_LIMIT", len(CHART) - 1)
    large = await picture(kernel, {"id": id, "path": f"{work}/charts/big.png"})
    assert (large["size"], large["large"], large["data"]) == (len(CHART), True, None)
    return id


async def test_a_file_the_conversation_names_is_read_on_the_local_computer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    work = await project(tmp_path)
    harness = FakeHarness()
    data = tmp_path / "data"
    with own_tmux(data):
        async with running(data, harness) as (kernel, _place):
            await check_serving(kernel, harness, work, monkeypatch, "local")


async def test_a_file_the_conversation_names_is_read_on_another_computer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    work = await project(tmp_path)
    place, harness = ProcessPlace(), FakeHarness()
    async with running_fake(tmp_path / "data", harness, place) as kernel:
        id = await check_serving(kernel, harness, work, monkeypatch, "fake")
        assert any(FILES in command for command, _ in place.runs)
        place.reachable = PlaceState(reachable=False, reason="the machine is stopped")
        stopped = await reason(kernel, {"id": id, "path": "charts/build time.png"})
        assert stopped == "the machine is stopped"
