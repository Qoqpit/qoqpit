"""Files a person attaches to a message: sent from the page in parts over its WebSocket, kept
in a folder of the session on its place, the local computer and another one alike, given to
the agent before the words as their paths, in one message and once, shown with the message,
and removed with the session; a file over the limit, a part out of order, a call without the
WebSocket and a place that cannot keep it refused with the reason."""

import base64
from pathlib import Path
from typing import Any
from uuid import uuid4

import anyio
import pytest

from qoqpit.kernel import attachments
from qoqpit.kernel.api.events import Connection
from qoqpit.kernel.api.rpc import answer
from qoqpit.kernel.api.table import NEEDS_WEBSOCKET, Caller, RpcError
from qoqpit.kernel.chat_files import ChatFile, given_words, typed_path, without_files
from qoqpit.kernel.core import Kernel
from qoqpit.kernel.places import PlaceState
from qoqpit.testing.fake_harness import FakeHarness, Finishes, Says, Takes
from qoqpit.testing.places import FakePlace
from tests.chats import chat, texts, usage
from tests.places import own_tmux
from tests.sessions import create, refusal, running
from tests.test_chat_images import CHART
from tests.test_sessions_local import running as running_locally

pytestmark = pytest.mark.anyio

ATTACH = "kernel.sessions.attach"
SEND = "kernel.sessions.send"
SUMMARY = b"# Release 4.2\n\n11 fixes, 5 features.\n"
MIMES = {"png": "image/png", "md": "text/markdown", "txt": "text/plain"}


def echo() -> FakeHarness:
    """A harness whose agent takes each message at once and answers it."""
    return FakeHarness(answer=lambda _text: [Says("Read them.", usage("r1")), Finishes()])


async def call(kernel: Kernel, connection: Connection | None, method: str, params: Any) -> Any:
    """Call a method as a client over the WebSocket does, or over HTTP without `connection`."""
    request = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
    response = await answer(kernel.table, request, Caller(connection))
    if "error" in response:
        error = response["error"]
        raise RpcError(error["code"], error["message"], error.get("data"))
    return response["result"]


async def attach(
    kernel: Kernel, connection: Connection, id: str, name: str, data: bytes
) -> dict[str, Any]:
    """Send `data` as the page does: a part of at most `PART` bytes at a time, in order, with
    the type the browser names from its extension."""
    mime = MIMES.get(name.rpartition(".")[2], "")
    upload, found = uuid4().hex, {}
    for offset in range(0, len(data), attachments.PART):
        part = base64.b64encode(data[offset : offset + attachments.PART]).decode()
        params = {"id": id, "upload": upload, "name": name, "mime": mime, "size": len(data)}
        found = await call(kernel, connection, ATTACH, params | {"offset": offset, "data": part})
    assert found["received"] == len(data)
    file: dict[str, Any] = found["file"]
    return file


async def reason(kernel: Kernel, connection: Connection | None, params: Any) -> str:
    with pytest.raises(RpcError) as raised:
        await call(kernel, connection, ATTACH, params)
    found: str = raised.value.data["reason"]
    return found


def test_the_agent_is_given_each_path_and_a_space_then_the_words() -> None:
    assert typed_path("/home/ann/.qoqpit/launches/s-file-1/checks.png") == (
        "/home/ann/.qoqpit/launches/s-file-1/checks.png"
    )
    assert typed_path("/Users/Ann Lee/it's.md") == "'/Users/Ann Lee/it'\\''s.md'"
    assert attachments.kept_name("../My chart (final).PNG", "image/png") == "My_chart_final_.PNG"
    assert attachments.kept_name(".env", "") == "env"
    assert attachments.kept_name("paste", "image/png") == "paste.png"
    assert attachments.size_text(31 * 1024 * 1024) == "31 MB"
    assert attachments.size_text(2048) == "2 KB"
    assert attachments.size_text(4404019) == "4.2 MB"


async def test_files_sent_in_parts_reach_the_agent_before_the_words_once_and_show_apart(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(attachments, "PART", 7)
    harness, place, connection = echo(), FakePlace(), Connection()
    async with running(None, harness, place) as kernel:
        id = (await create(kernel))["id"]
        chart = await attach(kernel, connection, id, "checks.png", CHART)
        summary = await attach(kernel, connection, id, "summary.md", SUMMARY)
        folder = f"{FakePlace.LAUNCHES}/{id}-file-{summary['id']}"
        assert summary["path"] == f"{folder}/summary.md"
        assert place.files[summary["path"]].data == SUMMARY
        assert place.files[chart["path"]].data == CHART
        assert summary.get("image") is None
        assert (chart["image"]["width"], chart["image"]["height"]) == (12, 6)

        words = "Put both under the 4.2 heading."
        params = {"id": id, "text": words, "files": [chart["id"], summary["id"]]}
        sent = await kernel.call(SEND, params | {"operationKey": "k1"})
        again = await kernel.call(SEND, params | {"operationKey": "k1"})
        await anyio.wait_all_tasks_blocked()
        page = await chat(kernel, id)

    given = f"{chart['path']} {summary['path']} {words}"
    assert harness.session(id).received == [given]
    assert (again["event"]["id"], again["event"]["text"]) == (sent["event"]["id"], words)
    assert [file["name"] for file in sent["event"]["files"]] == ["checks.png", "summary.md"]
    assert sent["event"]["images"] == [chart["image"]]
    person = page["events"][0]
    assert (person["text"], person["files"], person["images"]) == (
        words,
        [chart, summary],
        [chart["image"]],
    )
    assert texts(page["events"]) == [words, "Read them."]


async def test_a_file_alone_is_a_message_and_a_retry_never_gives_it_twice(tmp_path: Path) -> None:
    harness, place, connection = FakeHarness(), FakePlace(), Connection()
    async with running(tmp_path, harness, place) as kernel:
        id = (await create(kernel))["id"]
        agent = harness.session(id)
        agent.play(Takes("Fix the test."), Says("Looking.", usage("r1")))
        await anyio.wait_all_tasks_blocked()
        file = await attach(kernel, connection, id, "trace.log", b"Traceback\n")
        params = {"id": id, "text": "  ", "files": [file["id"]], "operationKey": "once"}
        first = await kernel.call(SEND, params)

    async with running(tmp_path, harness, place) as kernel:
        retried = await kernel.call(SEND, params)
        waiting = (await chat(kernel, id))["waiting"]
        changed = await refusal(kernel, SEND, params | {"text": "Also this."})

    assert first["delivery"] == "queued"
    assert retried["event"]["id"] == first["event"]["id"]
    assert [(row["text"], row["files"]) for row in waiting] == [("", [file])]
    assert harness.session(id).received == [file["path"]]
    assert changed.data["reason"] == "the operation key was already used with different input"


async def test_a_reload_or_a_restart_keeps_what_was_attached(tmp_path: Path) -> None:
    harness, connection = echo(), Connection()
    async with running(tmp_path, harness, FakePlace()) as kernel:
        id = (await create(kernel))["id"]
        file = await attach(kernel, connection, id, "notes.txt", b"kept\n")

    async with running(tmp_path, harness, FakePlace()) as kernel:
        await kernel.call(SEND, {"id": id, "text": "Read it.", "files": [file["id"]]})
        await anyio.wait_all_tasks_blocked()
        (person, _) = (await chat(kernel, id))["events"]
        unknown = await refusal(kernel, SEND, {"id": id, "text": "Again", "files": ["gone"]})
        command = await refusal(kernel, SEND, {"id": id, "text": "/clear", "files": [file["id"]]})
        empty = await refusal(kernel, SEND, {"id": id, "text": " "})

    assert harness.session(id).received[-1] == f"{file['path']} Read it."
    assert (person["text"], person["files"]) == ("Read it.", [file])
    assert unknown.data["reason"] == "a file is not attached to this session; attach it again"
    assert command.data["reason"] == "a command is sent without files"
    assert empty.code != 0


async def test_limits_order_and_the_page_alone_are_kept_and_said(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    connection = Connection()
    async with running(None, echo(), FakePlace()) as kernel:
        id = (await create(kernel))["id"]
        limits = await kernel.call("kernel.sessions.attachLimits")
        assert limits == {"size": attachments.LIMIT, "part": attachments.PART}
        base = {"id": id, "upload": "u" * 16, "name": "checks-full.png", "mime": "image/png"}
        large = base | {"size": 31 * 1024 * 1024, "data": ""}
        said = "checks-full.png is 31 MB. Files up to 25 MB can be attached."
        assert await reason(kernel, connection, large) == said
        with pytest.raises(RpcError) as raised:
            await call(kernel, None, ATTACH, base | {"size": 3, "data": "YWJj"})
        assert raised.value.code == NEEDS_WEBSOCKET
        monkeypatch.setattr(attachments, "PART", 2)
        first = base | {"size": 4, "data": base64.b64encode(b"ab").decode()}
        assert (await call(kernel, connection, ATTACH, first))["received"] == 2
        late = first | {"offset": 3}
        assert await reason(kernel, connection, late) == (
            "the part does not follow the one before; attach the file again"
        )
        assert await reason(kernel, connection, first | {"data": "not base64!"}) == (
            "the part is not base64"
        )
        assert await reason(kernel, Connection(), first | {"offset": 2}) == (
            "the part does not follow the one before; attach the file again"
        )


async def test_a_file_the_place_cannot_keep_is_refused_and_nothing_is_attached() -> None:
    place, connection = FakePlace(), Connection()
    async with running(None, echo(), place) as kernel:
        id = (await create(kernel))["id"]
        place.reachable = PlaceState(reachable=False, reason="the machine is stopped")
        params = {"id": id, "upload": "u" * 16, "name": "a.txt", "size": 1, "data": "YQ=="}
        said = await reason(kernel, connection, params)
        record = kernel.sessions.record(id)

    assert said == "a.txt could not be stored on the session's computer: the machine is stopped"
    assert record.attachments == []


async def test_the_files_go_with_the_session_on_another_computer() -> None:
    place, connection = FakePlace(), Connection()
    async with running(None, echo(), place) as kernel:
        id = (await create(kernel))["id"]
        file = await attach(kernel, connection, id, "a.txt", b"a")
        assert file["path"] in place.files
        await kernel.call("kernel.sessions.end", {"id": id})
        assert file["path"] not in place.files
        params = {"id": id, "upload": "v" * 16, "name": "b", "size": 1, "data": "Yg=="}
        ended = await reason(kernel, connection, params)

    assert ended == "the session has ended"


async def test_the_files_go_with_the_session_on_the_local_computer(tmp_path: Path) -> None:
    data, work, connection = tmp_path / "data", tmp_path / "work", Connection()
    work.mkdir()
    harness = echo()
    with own_tmux(data):
        async with running_locally(data, harness) as (kernel, _place):
            id = (await create(kernel, place="local", folder=str(work)))["id"]
            file = await attach(kernel, connection, id, "chart.png", CHART)
            kept = anyio.Path(file["path"])
            assert await kept.read_bytes() == CHART
            assert not Path(file["path"]).is_relative_to(work)
            await kernel.call(SEND, {"id": id, "text": "See it.", "files": [file["id"]]})
            await anyio.wait_all_tasks_blocked()
            picture = await kernel.call(
                "kernel.sessions.chat.image",
                {"id": id, "event": (await chat(kernel, id))["events"][0]["id"], "index": 0},
            )
            await kernel.call("kernel.sessions.end", {"id": id})
            assert not await kept.exists()

    assert harness.session(id).received == [f"{file['path']} See it."]
    assert base64.b64decode(picture["data"]) == CHART


def test_the_words_shown_leave_out_the_paths_the_agent_was_given() -> None:
    files = [
        ChatFile(id="a", name="a.png", mime="image/png", size=1, path="/x/a.png"),
        ChatFile(id="b", name="b b.md", mime="", size=1, path="/x/b b.md"),
    ]
    given = given_words("Look\nhere", files)
    assert given == "/x/a.png '/x/b b.md' Look\nhere"
    assert without_files(given, files) == "Look\nhere"
    assert without_files(given_words("", files), files) == ""
    assert without_files("[Image #1] Look", files) == "[Image #1] Look"
