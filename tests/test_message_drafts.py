"""A message from another session is pasted, recognised in the agent's box and sent once."""

import json
from pathlib import Path
from typing import Any

import anyio
import pytest

from qoqpit.kernel.message_records import message_launch
from tests.messages import listed, reached
from tests.test_codex_local import call, chat, state
from tests.test_waiting_broker import screen_contains, start
from tests.test_waiting_removal import Machine, configured_machine, lose_enter, machine, press

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("measure_plugin_launchers")]
SHORT = (
    "Krótka wiadomość próbna — sprawdzam dostarczanie między sesjami; zażółć gęślą jaźń. "
    "Odpowiedz jednym słowem OK i nie uruchamiaj poleceń, dziękuję!!"
)
LONG = "\n\n".join(
    f"Akapit {number} — zażółć gęślą jaźń, „cudzysłów” i 'apostrof'. "
    + " ".join(["Zdanie próbne."] * 20)
    for number in range(1, 6)
)
SECOND = "Druga, krótsza wiadomość — gęślą jaźń"
HARNESSES = ["claude-code", "codex", "copilot"]


def filling(width: int) -> str:
    """A line that fills Copilot's input rows at `width` columns, so its cursor takes a row."""
    return ("zażółć gęślą jaźń " * 20)[: width - 6] + "!"


WIDTHS = [63, 80, 150]
SENT = [
    pytest.param(harness, width, text, id=f"{harness}-{width}-{name}")
    for harness in HARNESSES
    for width in WIDTHS
    for name, text in (("one-line", SHORT), ("several-lines", LONG))
] + [
    pytest.param("copilot", width, f"{SHORT}\n{filling(width)}", id=f"copilot-{width}-full-row")
    for width in WIDTHS
]


async def message(machine: Machine, sender: dict[str, Any], to: str, text: str) -> None:
    identity = (
        machine.files
        / "plugin-data"
        / "local-place"
        / "launches"
        / message_launch(sender["id"])
        / "identity.json"
    )
    key = json.loads(identity.read_text())["key"]
    await call(machine.kernel, "kernel.messages.send", key=key, to=to, text=text)


async def sessions(
    machine: Machine, harness: str, width: int, height: int = 40
) -> tuple[dict[str, Any], ...]:
    sender = await start(machine, "claude-code", "Sender")
    recipient = await start(machine, harness, "Recipient")
    for session in (sender, recipient):
        await state(machine.kernel, session["id"], "idle")
    terminal = {"place": "local", "name": recipient["terminal"], "width": width, "height": height}
    await call(machine.kernel, "kernel.terminals.resize", **terminal)
    # A key makes the stand-in draw its screen again at the new size.
    await press(machine, recipient["terminal"], b"\x15")
    return sender, recipient


def given_once(events: list[tuple[str, str]], text: str) -> bool:
    """The message reached the agent once, and the agent answered it once."""
    [(kind, given), *rest] = [event for event in events if event[1].endswith(text)]
    return kind == "session" and rest == [("agent", f"Echo: {given}")]


@pytest.mark.parametrize(("harness", "width", "text"), SENT)
async def test_a_message_is_recognised_in_the_box_and_sent_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, harness: str, width: int, text: str
) -> None:
    async with machine(tmp_path, monkeypatch, ssh=False) as host:
        sender, recipient = await sessions(host, harness, width)
        id = recipient["id"]
        await message(host, sender, id, text)
        [delivered] = await reached(host.kernel, id)
        assert delivered["offers"] == 1
        events = await chat(host.kernel, id, 2, messages_only=True)
        assert given_once(events, text)
        page = await call(host.kernel, "kernel.sessions.chat", id=id)
        assert page["waiting"] == []


async def test_a_message_after_a_longer_one_is_sent_from_the_spaces_copilot_leaves(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with machine(tmp_path, monkeypatch, ssh=False) as host:
        sender, recipient = await sessions(host, "copilot", 80)
        id = recipient["id"]
        await message(host, sender, id, SHORT)
        await chat(host.kernel, id, 2, messages_only=True)
        await message(host, sender, id, SECOND)
        events = await chat(host.kernel, id, 4, messages_only=True)
        assert given_once(events, SHORT)
        assert given_once(events, SECOND)
        found = await listed(host.kernel, id)
        assert [(m["state"], m["offers"]) for m in found] == [("delivered", 1)] * 2


async def test_a_message_waits_behind_a_draft_the_box_shows_instead_of_its_paste(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "copilot-home"
    home.mkdir()
    (home / "replace-next-paste").write_text("Szkic osoby, nie wiadomość")
    monkeypatch.setenv("COPILOT_HOME", str(home))
    async with machine(tmp_path, monkeypatch, ssh=False) as host:
        sender, recipient = await sessions(host, "copilot", 80)
        id, terminal = recipient["id"], recipient["terminal"]
        await message(host, sender, id, "Pierwsza wiadomość")
        await reached(host.kernel, id, "offered")
        row = await uncertain(host, id)
        assert "\u201cSzkic osoby, nie wiadomość\u201d" in row["waitingReason"]
        await message(host, sender, id, "Druga wiadomość")
        await anyio.sleep(1)
        async with host.place.attach(terminal) as client:
            screen = await client.read()
        assert b"Druga" not in screen
        assert "Szkic osoby, nie wiadomość".encode() in screen
        found = await call(host.kernel, "kernel.messages.list", session=id)
        assert [m["state"] for m in found["messages"]] == ["offered", "offered"]


@pytest.mark.parametrize("width", [63, 80])
async def test_a_message_taller_than_claude_codes_box_is_sent_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, width: int
) -> None:
    async with machine(tmp_path, monkeypatch, ssh=False) as host:
        sender, recipient = await sessions(host, "claude-code", width, 24)
        id = recipient["id"]
        await message(host, sender, id, SHORT)
        [delivered] = await reached(host.kernel, id)
        assert delivered["offers"] == 1
        assert given_once(await chat(host.kernel, id, 2, messages_only=True), SHORT)


@pytest.mark.parametrize("width", WIDTHS)
async def test_a_tall_message_whose_end_did_not_arrive_is_left_saying_what_copilots_box_shows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, width: int
) -> None:
    home = tmp_path / "copilot-home"
    home.mkdir()
    # The paste arrives without its last paragraph, so the box shows another end.
    (home / "replace-next-paste").write_text(LONG.rpartition("\n\n")[0])
    monkeypatch.setenv("COPILOT_HOME", str(home))
    async with machine(tmp_path, monkeypatch, ssh=False) as host:
        sender, recipient = await sessions(host, "copilot", width)
        id = recipient["id"]
        await message(host, sender, id, LONG)
        row = await uncertain(host, id)
        assert "showed other text: \u201c" in row["waitingReason"]
        assert "próbne" in row["waitingReason"]
        events = (await call(host.kernel, "kernel.sessions.chat", id=id))["events"]
        assert [event for event in events if event["kind"] == "message"] == []
        found = await call(host.kernel, "kernel.messages.list", session=id)
        assert [(m["state"], m["offers"]) for m in found["messages"]] == [("offered", 1)]


async def uncertain(machine: Machine, id: str) -> dict[str, Any]:
    with anyio.fail_after(5):
        while True:
            page = await call(machine.kernel, "kernel.sessions.chat", id=id)
            if page["waiting"] and page["waiting"][0].get("uncertain"):
                row: dict[str, Any] = page["waiting"][0]
                return row
            await anyio.sleep(0.05)


@pytest.mark.parametrize(
    ("harness", "width", "height"),
    [
        *((harness, 150, 40) for harness in HARNESSES),
        pytest.param("claude-code", 80, 24, id="claude-code-scrolled"),
    ],
)
async def test_after_a_restart_the_earlier_paste_in_the_box_is_sent_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, harness: str, width: int, height: int
) -> None:
    with configured_machine(tmp_path, monkeypatch, ssh=False) as prepared:
        async with prepared.running() as before:
            sender, recipient = await sessions(before, harness, width, height)
            id, terminal = recipient["id"], recipient["terminal"]
            with monkeypatch.context() as patch:
                lose_enter(patch, before.place)
                await message(before, sender, id, SHORT)
                await reached(before.kernel, id, "offered")
                with anyio.fail_after(5):
                    await screen_contains(before.place, terminal, "dziękuję!!", expected=True)
        async with prepared.running() as after:
            [delivered] = await reached(after.kernel, id, offers=2)
            assert delivered["state"] == "delivered"
            events = await chat(after.kernel, id, 2, messages_only=True)
            assert given_once(events, SHORT)
            await press(after, terminal, b"\x15")
            await call(after.kernel, "kernel.sessions.end", id=id)
