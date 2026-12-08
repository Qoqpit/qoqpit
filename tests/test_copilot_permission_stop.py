"""Stopping a pending Copilot permission through the public API and chat."""

from pathlib import Path

import anyio
import pytest
from playwright.sync_api import Browser, expect

from qoqpit.kernel.api.table import REFUSED, RpcError
from qoqpit.kernel.core import Kernel
from qoqpit.kernel.places import PLACES
from qoqpit.testing.fake_harness import FakeHarness
from tests.copilot_stand_in import PERMISSION
from tests.kernel import free_port
from tests.page import Opened, served
from tests.test_chat_page import choose
from tests.test_codex_local import state
from tests.test_copilot import ESC, CopilotPlace

pytestmark = pytest.mark.usefixtures("copilot_cli")
NEW = {"harness": "copilot", "place": "fake", "folder": "/work", "name": "Permission"}
BEFORE_PROMPT = (
    "No key was sent. Press Stop again when Copilot shows the permission prompt for this request."
)
TRUST = "╭──╮\n│ Confirm folder trust │\n│ esc to cancel │\n╰──╯"


@pytest.mark.anyio
async def test_stop_waits_for_the_matching_permission_prompt_without_typing(tmp_path: Path) -> None:
    place = CopilotPlace()
    kernel = Kernel(tmp_path / "data")
    kernel.contributions.add(PLACES, "test", place)
    async with kernel.running():
        started = await kernel.call("kernel.sessions.create", NEW)
        id, terminal = started["id"], started["terminal"]
        driver = place.drivers[terminal]
        driver.screen(draft="Keep this draft")
        driver.write("assistant.turn_start", {})
        driver.write("permission.requested", {"requestId": "permission"})
        assert (await state(kernel, id, "waiting"))["waitingFor"] == "permission"

        for unrelated in (None, TRUST):
            if unrelated is not None:
                place.terminals_by_name[terminal].screen[:] = unrelated.encode()
            with pytest.raises(RpcError) as error:
                await kernel.call("kernel.sessions.stop", {"id": id})
            assert error.value.code == REFUSED
            assert error.value.data["reason"] == BEFORE_PROMPT
            assert place.typed[terminal] == []
            kept = await kernel.call("kernel.sessions.get", {"id": id})
            assert (kept["state"], kept["waitingFor"]) == ("waiting", "permission")

        captures = place.captures
        driver.screen(PERMISSION)
        with anyio.fail_after(5):
            while place.captures == captures:  # noqa: ASYNC110 - watch for a read of the visible prompt
                await anyio.sleep(0.02)
        assert place.typed[terminal] == []

        await kernel.call("kernel.sessions.stop", {"id": id})
        await state(kernel, id, "idle")
        assert place.typed[terminal] == [ESC]


def test_chat_explains_the_early_stop_and_allows_an_explicit_escape_after_the_prompt(
    browser: Browser, tmp_path: Path
) -> None:
    place = CopilotPlace()
    with served(tmp_path / "data", free_port(), FakeHarness(), place=place) as kernel:
        started = kernel.call("kernel.sessions.create", NEW)
        driver = place.drivers[started["terminal"]]
        opened = Opened(browser.new_context(), kernel.address)
        try:
            page = opened.page
            choose(page, "Permission")

            async def request() -> None:
                driver.write("assistant.turn_start", {})
                driver.write("permission.requested", {"requestId": "permission"})

            kernel.run(request)
            expect(page.locator(".chat-state")).to_have_text("Waiting for permission")
            page.get_by_role("button", name="Esc to stop", exact=True).click(timeout=1500)
            alert = page.locator(".chat-unsent-text")
            expect(alert).to_contain_text(BEFORE_PROMPT)
            expect(page.locator(".chat-state")).to_have_text("Waiting for permission")

            async def reveal() -> None:
                driver.screen(PERMISSION)

            kernel.run(reveal)
            page.locator(".chat-text").press("Escape")
            expect(page.locator(".chat-state")).to_have_text("Idle")
            expect(alert).to_be_hidden()
        finally:
            opened.close()
