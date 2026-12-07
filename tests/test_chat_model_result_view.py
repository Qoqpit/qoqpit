"""Interactive command status and a settled receipt through chat reconnects."""

from collections.abc import Iterator

import pytest
from playwright.sync_api import Browser, Page

from tests.test_chat_logic import modules_page, run


@pytest.fixture
def page(browser: Browser) -> Iterator[Page]:
    with modules_page(browser) as opened:
        yield opened


def test_a_picker_is_read_on_reconnect_and_its_result_replaces_the_wait(page: Page) -> None:
    result = run(
        page,
        """
        const t = await fakeChat();
        const id = 'a';
        const reads = () => t.pending('kernel.sessions.chat');
        const sends = () => t.kernel.sockets
          .flatMap((socket) => socket.sent)
          .filter((request) => request.method === 'kernel.sessions.send');
        const reconnect = async () => {
          t.kernel.socket().close();
          t.kernel.waits.at(-1).run();
          t.kernel.socket().open();
          t.kernel.socket().reply({ sequence: 1, reload: true, run: 'new' });
          await settle();
        };
        const status = () => ({
          waiting: t.root.querySelector('.chat-queue .msg-result')?.textContent ?? null,
          done: t.root.querySelector('.chat-items .msg-result')?.textContent ?? null,
          ordinaryMarker: t.root.querySelector('.chat-queue .msg-mark')?.textContent ?? null,
          sends: sends().length,
        });
        t.chat.show(session(id));
        await t.reply(reads()[0], EMPTY);
        t.type('/model');
        t.press('Enter');
        const command = event('local', { text: '/model', sender: { kind: 'person' } });
        const checking = { ...command, waiting: true, result: 'Choose a model in the terminal.' };
        await t.reply(sends()[0], { delivery: 'delivered', event: checking });
        const steps = [status()];
        await reconnect();
        await t.reply(reads().at(-1), { ...EMPTY, waiting: [checking] });
        steps.push(status());
        const finished = { ...command, result: 'Model selection cancelled.' };
        await t.change({ session: id, replaces: command.id, event: finished });
        steps.push(status());
        await reconnect();
        await t.reply(reads().at(-1), { ...EMPTY, events: [finished] });
        steps.push(status());
        t.type('My next message');
        t.press('Enter');
        steps.push(sends().map((request) => request.params.text));
        return steps;
        """,
    )
    choosing = {
        "waiting": "Choose a model in the terminal.",
        "done": None,
        "ordinaryMarker": None,
        "sends": 1,
    }
    cancelled = {
        "waiting": None,
        "done": "Model selection cancelled.",
        "ordinaryMarker": None,
        "sends": 1,
    }
    assert result == [choosing, choosing, cancelled, cancelled, ["/model", "My next message"]]
