"""Reproduce the unframed composer through Codex's send path."""

import pytest

from qoqpit.kernel.harnesses import LaunchRequest, Running
from qoqpit.kernel.places import InputUncertainError
from qoqpit.testing.places import FakeAttachment
from tests.codex import APPROVAL, BOX, CodexPlace, codex, draft_screen

pytestmark = pytest.mark.anyio

SHORTCUTS = "  ← for agents · ? for shortcuts"
WARNING = "⚠ 1 warning · f2 to view"
LONG_ROW = "Confirm the terminal has processed the first part of this message"
STATUS = "  fixture-model low · /fixture/work · Standard"
MODEL_PICKER = (
    "  Select Model and Effort\r\n\r\n"
    "\u203a 1. Fixture model\r\n"
    "  2. Another fixture model\r\n\r\n"
    "  enter select · esc back\x1b[51;159H"
).encode()


def unframed(prompt: str, *, hints: bool = True, warning: bool = True) -> bytes:
    prompt_rows = prompt.split("\n")
    column = len(prompt_rows[-1]) + 3 if not hints else 3
    hints_row = SHORTCUTS if hints else ""
    if warning:
        hints_row = hints_row.ljust(133) + WARNING
    rows = [""] * (48 - len(prompt_rows))
    rows += [f"\x1b[1m\u203a\x1b[0m {prompt_rows[0]}"]
    rows += [f"  {row}" for row in prompt_rows[1:]]
    rows += ["", STATUS, hints_row]
    return "\r\n".join(rows).encode() + f"\x1b[48;{column}H".encode()


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.mark.parametrize(
    ("before", "after", "text", "delivery"),
    [
        pytest.param(
            BOX.encode(), draft_screen("One\nTwo").encode(), "One\nTwo", "delivered", id="framed"
        ),
        pytest.param(
            BOX.encode(),
            BOX.replace("Ask Codex to do anything", "\r\n  One\r\n  Two\r\n").encode(),
            "\nOne\nTwo\n",
            "delivered",
            id="framed-with-blank-edge-rows",
        ),
        pytest.param(
            unframed("Ask Codex to do anything"),
            unframed("One\nTwo", hints=False),
            "One\nTwo",
            "delivered",
            id="unframed",
        ),
        pytest.param(
            unframed("Ask Codex to do anything", warning=False),
            unframed("One\nTwo", hints=False, warning=False),
            "One\nTwo",
            "delivered",
            id="without-warning",
        ),
        pytest.param(
            unframed("Ask Codex to do anything"),
            APPROVAL.encode(),
            "One\nTwo",
            "queued",
            id="approval-after-paste",
        ),
        pytest.param(
            unframed("Ask Codex to do anything"),
            MODEL_PICKER,
            "One\nTwo",
            "queued",
            id="picker-after-paste",
        ),
        pytest.param(
            unframed("Ask Codex to do anything"),
            unframed("", hints=False, warning=False),
            "One\nTwo",
            "queued",
            id="empty-after-paste",
        ),
        pytest.param(
            unframed("Ask Codex to do anything"),
            unframed(LONG_ROW + "\nextraordinary", hints=False),
            LONG_ROW + " extraordinary",
            "delivered",
            id="word-wrap-at-78-columns",
        ),
        pytest.param(
            unframed("Ask Codex to do anything"),
            unframed("Keep\nthis line", hints=False),
            "Keep this line",
            "uncertain",
            id="new-line-where-the-word-fits",
        ),
        pytest.param(
            unframed("Ask Codex to do anything"),
            unframed("Edited\nthis line", hints=False),
            "Keep this line",
            "uncertain",
            id="different-first-row",
        ),
    ],
)
async def test_codex_checks_the_current_composer_before_paste_and_enter(
    monkeypatch: pytest.MonkeyPatch, before: bytes, after: bytes, text: str, delivery: str
) -> None:
    place, harness = CodexPlace(), codex(start=0.1)
    launch = await harness.launch(LaunchRequest("s1", "/work"), place)
    terminal = (await place.start(launch.terminal("s1", width=78))).name
    place.terminals_by_name[terminal].output(before)
    keys: list[bytes] = []

    async def send(attachment: FakeAttachment, data: bytes) -> None:
        keys.append(data)
        if data.startswith(b"\x1b[200~"):
            attachment.terminal.screen.clear()
            attachment.terminal.output(after)

    monkeypatch.setattr(FakeAttachment, "send", send)
    async with harness.open(Running("s1", launch, terminal), place) as session:
        if delivery == "uncertain":
            with pytest.raises(InputUncertainError, match="unconfirmed draft"):
                await session.send(text)
        else:
            assert await session.send(text) == delivery
    assert keys == [
        b"\x1b[200~" + text.encode() + b"\x1b[201~",
        *([b"\r"] if delivery == "delivered" else []),
    ]


@pytest.mark.parametrize(
    "screen",
    [
        pytest.param(
            b"\xe2\x80\xba Ask Codex to do anything\r\nThe previous turn\r\n", id="history"
        ),
        pytest.param(
            unframed("Ask Codex to do anything").replace(b"\x1b[48;3H", b"\x1b[35;3H"),
            id="history-with-footer",
        ),
        pytest.param(unframed("/", hints=False, warning=False), id="command-selector"),
        pytest.param(MODEL_PICKER, id="model-picker"),
        pytest.param(
            unframed("Ask Codex to do anything") + b"\r\n" + APPROVAL.encode(),
            id="native-approval",
        ),
    ],
)
async def test_codex_sends_no_keys_to_history_or_a_native_menu(
    monkeypatch: pytest.MonkeyPatch, screen: bytes
) -> None:
    place, harness = CodexPlace(), codex(start=0.1)
    launch = await harness.launch(LaunchRequest("s1", "/work"), place)
    terminal = (await place.start(launch.terminal("s1"))).name
    place.terminals_by_name[terminal].output(screen)
    keys: list[bytes] = []

    async def send(_attachment: FakeAttachment, data: bytes) -> None:
        keys.append(data)

    monkeypatch.setattr(FakeAttachment, "send", send)
    async with harness.open(Running("s1", launch, terminal), place) as session:
        assert await session.send("Wait here") == "queued"
    assert keys == []
