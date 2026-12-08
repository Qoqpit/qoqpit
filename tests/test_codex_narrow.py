"""A Codex session shown narrow, its status line wrapped under a long title, takes messages."""

from pathlib import Path

import anyio
import pytest

from tests.test_codex_local import call, chat, state
from tests.test_waiting_broker import screen_contains, start
from tests.test_waiting_removal import machine, press

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("measure_plugin_launchers")]
TITLE = "Sprawdź dostarczanie wiadomości między sesjami w wąskim terminalu"


@pytest.mark.parametrize("width", [40, 63])
async def test_a_narrow_codex_named_at_length_takes_the_next_message(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, width: int
) -> None:
    monkeypatch.setenv("QOQPIT_FIXTURE_TITLE", TITLE)
    async with machine(tmp_path, monkeypatch, ssh=False) as host:
        session = await start(host, "codex", "Narrow")
        id, terminal = session["id"], session["terminal"]
        await state(host.kernel, id, "idle")
        resize = {"place": "local", "name": terminal, "width": width, "height": 24}
        await call(host.kernel, "kernel.terminals.resize", **resize)
        await press(host, terminal, b"\x15")
        await call(host.kernel, "kernel.sessions.send", id=id, text="Pierwsza wiadomość")
        await chat(host.kernel, id, 2, messages_only=True)
        await state(host.kernel, id, "idle")
        with anyio.fail_after(5):
            await screen_contains(host.place, terminal, "terminalu", expected=True)
        sent = await call(host.kernel, "kernel.sessions.send", id=id, text="Druga wiadomość")
        assert sent["delivery"] == "delivered"
        assert (await chat(host.kernel, id, 4, messages_only=True))[2:] == [
            ("person", "Druga wiadomość"),
            ("agent", "Echo: Druga wiadomość"),
        ]
