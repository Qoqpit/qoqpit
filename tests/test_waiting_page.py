"""A pre-upgrade waiting row is visible at its old time after a restart."""

import json
from pathlib import Path

from playwright.sync_api import Browser, expect

from qoqpit.testing.fake_harness import FakeHarness, Takes
from tests.kernel import free_port
from tests.page import Opened, served
from tests.test_chat_page import choose, create, play


def test_an_old_waiting_message_has_its_reason_and_can_be_removed_from_history(
    browser: Browser, tmp_path: Path
) -> None:
    data, harness = tmp_path / "data", FakeHarness()
    with served(data, free_port(), harness) as first:
        id = create(first, "Kept conversation")
        play(first, id, Takes("Before the old message."))
        sent = first.call("kernel.sessions.send", {"id": id, "text": "Old waiting message."})
        play(first, id, Takes("After the old message."))

    old = sent["event"]
    path = data / "chats" / f"{id}.json"
    kept = json.loads(path.read_text())
    kept.pop("inputPhase", None)
    kept.pop("nativeQueue", None)
    path.write_text(json.dumps(kept))

    with served(data, free_port(), harness) as restarted:
        opened = Opened(browser.new_context(), restarted.address)
        try:
            page = opened.page
            choose(page, "Kept conversation")
            messages = page.locator(".chat-items .msg .msg-body")
            expect(messages).to_have_text(
                [
                    "Before the old message.",
                    "Old waiting message.",
                    "After the old message.",
                ]
            )
            row = page.locator(".chat-items .msg", has_text="Old waiting message.")
            expect(row.get_by_text("Not delivered", exact=True)).to_be_visible()
            expect(row.locator(".msg-check-draft")).to_contain_text("whether typing had begun")
            expect(row.locator("time")).to_have_attribute("datetime", old["at"])
            row.get_by_role("button", name="Remove waiting message").click()
            expect(messages).to_have_text(["Before the old message.", "After the old message."])
            assert restarted.call("kernel.sessions.chat", {"id": id})["waiting"] == []
        finally:
            opened.close()


def test_two_chat_views_show_a_persons_draft_as_uncertain_after_a_restart(
    browser: Browser, tmp_path: Path
) -> None:
    data, harness = tmp_path / "data", FakeHarness()
    text = "My interrupted text"
    with served(data, free_port(), harness) as first:
        id = create(first, "Kept draft")
        harness.session(id).native_receipts = False
        sent = first.call("kernel.sessions.send", {"id": id, "text": text})
        assert harness.session(id).received == [text]

    with served(data, free_port(), harness) as restarted:
        one = Opened(browser.new_context(), restarted.address)
        two = Opened(browser.new_context(), restarted.address)
        try:
            for view in (one, two):
                choose(view.page, "Kept draft")
                row = view.page.locator(".msg.waiting", has_text=text)
                expect(row.get_by_text("Receipt uncertain", exact=True)).to_be_visible()
                expect(row.locator(".msg-check-draft")).to_have_text(
                    "Your message may still be in the agent's input box."
                )
            one.page.get_by_role("button", name="Remove waiting message").click()
            expect(two.page.locator(".msg.waiting", has_text=text)).to_have_count(0)
            assert restarted.call("kernel.sessions.chat", {"id": id})["waiting"] == [], sent
            assert harness.session(id).received == [text]
        finally:
            one.close()
            two.close()
