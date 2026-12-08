"""Follow a model picker opened by a specific chat submission, and drive the picker to change
a running session's model or reasoning level for that session only; type `/compact` to compact
its conversation now, whose end the rollout says (`rollout.Replies.compacted`)."""

import re
from collections import Counter
from collections.abc import Callable
from functools import partial
from typing import Any, Protocol

import anyio

from qoqpit.plugin_api import (
    DOWN,
    ENTER,
    ESCAPE,
    UP,
    Attachment,
    Change,
    ChangeOutcome,
    Changes,
    HarnessHistory,
    InputPosition,
    Model,
    Place,
    TerminalKeys,
    WaitingInput,
    paste_keys,
    terminal_snapshot,
)

COMMAND = "/model"
CHOICE = (
    "Choose a model in the terminal. Press S on the reasoning level to apply it "
    "to this session only, or Esc to go back."
)
CANCELLED = "Model selection cancelled."
POLL = 0.1
APPLY_READS = 3
MODEL_CHANGE = re.compile(
    rb"^\x1b\[2m\xe2\x80\xa2 \x1b\[0m(Model changed to [\w.-]+(?: [\w-]+)?"
    rb"(?: for this session only)?)\s*$"
)
TITLES = ("Select Model and Effort", "Select Reasoning Level", "Advanced Reasoning")
EFFORTS = {
    "low": "Low",
    "medium": "Medium",
    "high": "High",
    "xhigh": "Extra high",
    "max": "Max",
    "ultra": "Ultra",
}
CHANGES = Changes(frozenset({"model", "effort", "compaction"}), tuple(EFFORTS))
SGR = re.compile(rb"\x1b\[[0-?]*[ -/]*[@-~]")
ROW = re.compile(r"^\x00*(\u203a)?\x00*\s*\d+\.\s+([^\x00]+)")
CONFIRMED = re.compile(r"Model changed to (\S+)(?: (\S+))?( for this session only)?")
PASTE_PAUSE, ESCAPE_PAUSE, STEP_WAIT, CONFIRM = 0.2, 0.6, 3.0, 10.0


def model_picker(lines: list[str]) -> bool:
    if not lines or not re.fullmatch(r"enter (?:select|default · s session) · esc back", lines[-1]):
        return False
    return any(
        line in ("Select Model and Effort", "Advanced Reasoning")
        or line.startswith(
            (
                "Select Reasoning Level for ",
                "Select Additional Reasoning Level",
                "Advanced Reasoning for ",
            )
        )
        for line in lines[-22:-1]
    )


def confirmations(screen: bytes) -> Counter[str]:
    return Counter(
        match[1].decode() for row in screen.splitlines() if (match := MODEL_CHANGE.fullmatch(row))
    )


class ModelChoice:
    def __init__(
        self, place: Place, terminal: str, lines: Callable[[bytes], list[str]], timeout: float
    ) -> None:
        self.snapshot = partial(terminal_snapshot, place, terminal, timeout)
        self.lines, self.timeout = lines, timeout
        self.attempt: WaitingInput | None = None
        self.earlier: Counter[str] = Counter()
        self.settings = False
        self.composer_reads = 0

    def before_enter(self, screen: bytes) -> None:
        self.earlier = confirmations(screen)

    async def submitted(self, message: WaitingInput) -> None:
        if message.text != COMMAND:
            return
        # Observe the transition while the normal terminal writer still owns its input lock.
        with anyio.move_on_after(self.timeout):
            while True:
                screen = await self.snapshot()
                if model_picker(self.lines(screen)):
                    self.earlier |= confirmations(screen)
                    self.attempt = message
                    self.settings = False
                    self.composer_reads = 0
                    break
                await anyio.sleep(0.05)
        if self.attempt is message:
            await message.report_local(CHOICE, waiting=True)
        else:
            await message.unconfirmed()

    def applied(self, payload: dict[str, Any], position: InputPosition | None) -> None:
        attempt = self.attempt
        if (
            attempt is None
            or attempt.boundary is None
            or not attempt.boundary.after_paste(position)
            or not isinstance(settings := payload.get("thread_settings"), dict)
        ):
            return
        model, effort = settings.get("model"), settings.get("reasoning_effort")
        if isinstance(model, str) and isinstance(effort, str):
            self.settings = True

    async def observe(self, screen: bytes, *, composer: bool) -> None:
        message = self.attempt
        if message is None:
            return
        if not message.available:
            self.attempt = None
            return
        if model_picker(self.lines(screen)):
            self.composer_reads = 0
            self.earlier |= confirmations(screen)
            await message.report_local(CHOICE, waiting=True)
        elif composer:
            self.composer_reads += 1
            if self.composer_reads < APPLY_READS:
                return
            present = confirmations(screen)
            new = list((present - self.earlier).elements())
            if len(new) == 1:
                result = new[0]
            elif not new and not self.settings:
                result = CANCELLED
            else:
                result = "The model picker closed. Its selection could not be verified."
            await message.report_local(result)
            self.attempt = None

    async def change(self, session: "Terminal", change: Change) -> ChangeOutcome:
        """Choose the model and the reasoning level in the picker, and press `s` on the level,
        which keeps both for this session only; Enter there would save them as the default."""
        if change.kind not in CHANGES.kinds:
            return ChangeOutcome("refused", "Codex has no such setting.")
        keys = TerminalKeys(session.place, session.terminal, self.timeout)
        if (busy := await self.not_ready(session)) is not None:
            return ChangeOutcome("busy", busy)
        if change.kind == "compaction":
            session.replies.expect()
            await keys.press(paste_keys("/compact"))
            await anyio.sleep(PASTE_PAUSE)
            await keys.press(ENTER)
            return ChangeOutcome("applied")
        model = change.model
        effort = change.value if change.kind == "effort" else change.effort
        earlier = confirmations(await keys.screen())
        await keys.press(paste_keys(COMMAND))
        await anyio.sleep(PASTE_PAUSE)
        await keys.press(ENTER)
        try:
            return await self.choose(keys, change, model, effort, earlier)
        finally:
            for _ in range(4):
                screen = await keys.screen()
                if all(picker_rows(screen, title) is None for title in TITLES):
                    break
                await keys.press(ESCAPE)
                await anyio.sleep(ESCAPE_PAUSE)

    async def not_ready(self, session: "Terminal") -> str | None:
        if session.ended:
            return "Codex has ended."
        if self.attempt is not None:
            return "The model picker opened from the chat is still open."
        if session.history.state.activity != "idle":
            return "The agent is not idle."
        with anyio.fail_after(self.timeout):
            async with session.place.attach(session.terminal) as client:
                draft = await session._composer(client, None)  # noqa: SLF001 - the session's own reading of its message box
        if draft is None:
            return "Codex shows a question or a picker."
        return "The message box holds text." if draft else None

    async def choose(
        self,
        keys: TerminalKeys,
        change: Change,
        model: Model | None,
        effort: str | None,
        earlier: Counter[str],
    ) -> ChangeOutcome:
        named = (lambda row: same_row(row, model)) if model else (lambda row: "(current)" in row)
        if not await move(keys, TITLES[0], named):
            return ChangeOutcome("failed", "Codex's picker did not show the model.")
        await keys.press(ENTER)
        level = TITLES[1]
        if not await step(keys, level):
            return ChangeOutcome("failed", "Codex did not show the model's reasoning levels.")
        word = EFFORTS.get(effort or "", "")
        if effort in ("max", "ultra") and await move(keys, level, more_row):
            await keys.press(ENTER)
            level = TITLES[2]
        if not await move(keys, level, lambda row: label_of(row).lower() == word.lower()) and (
            change.kind == "effort" or not await move(keys, level, lambda row: "(default)" in row)
        ):
            return ChangeOutcome("failed", f"Codex's picker does not offer {word or effort}.")
        if "s session" not in " ".join(self.lines(await keys.screen())):
            return ChangeOutcome("failed", "Codex's picker did not offer this session only.")
        await keys.press(b"s")
        said = await keys.until(lambda screen: first(confirmations(screen) - earlier), CONFIRM)
        return verdict(said, change, model, effort)


def verdict(
    said: str | None, change: Change, model: Model | None, effort: str | None
) -> ChangeOutcome:
    """The outcome Codex's confirmation `said` gives the change."""
    found = None if said is None else CONFIRMED.fullmatch(said)
    if found is None:
        return ChangeOutcome("failed", "Codex did not confirm the change.")
    chosen, level_set, session_only = found.groups()
    wanted = change.value if change.kind == "model" else None if model is None else model.id
    if not session_only or (wanted and chosen != wanted):
        return ChangeOutcome("failed", f"Codex said: {said}")
    if change.kind == "effort" and level_set != effort:
        return ChangeOutcome("failed", f"Codex said: {said}")
    return ChangeOutcome("applied", model=chosen, effort=level_set)


class Terminal(Protocol):
    place: Place
    terminal: str
    ended: bool
    history: HarnessHistory
    replies: Any

    async def _composer(self, client: Attachment, expected: str | None) -> str | None: ...


def picker_rows(screen: bytes, title: str) -> list[tuple[bool, str]] | None:
    """The rows of the picker's step `title` as (marked, text before the row's description),
    or None while another screen shows."""
    lines = [SGR.sub(b"\x00", raw).decode(errors="replace") for raw in screen.split(b"\n")]
    plain = [" ".join(line.replace("\x00", "").split()) for line in lines]
    at = next((i for i in range(len(plain) - 1, -1, -1) if plain[i].startswith(title)), None)
    if at is None or not [line for line in plain if line][-1].endswith("esc back"):
        return None
    found = [ROW.match(line) for line in lines[at + 1 :]]
    return [(bool(row[1]), re.split(r"\s{2,}", row[2].strip())[0]) for row in found if row]


def label_of(row: str) -> str:
    text = row
    while (shorter := re.sub(r"\s*\((?:current|default)\)$", "", text)) != text:
        text = shorter
    return text


def same_row(row: str, model: Model) -> bool:
    return label_of(row).lower() in (model.name.lower(), model.id.lower())


def more_row(row: str) -> bool:
    return row.startswith("More reasoning")


async def step(keys: TerminalKeys, title: str) -> list[tuple[bool, str]] | None:
    return await keys.until(lambda screen: picker_rows(screen, title), STEP_WAIT)


async def move(keys: TerminalKeys, title: str, wanted: Callable[[str], bool]) -> bool:
    """Bring the picker's mark to the row `wanted` names; False when the step has none."""
    for _ in range(4):
        rows = await step(keys, title) or []
        to = next((i for i, (_, text) in enumerate(rows) if wanted(text)), None)
        at = marked_at(rows)
        if to is None or at is None:
            return False
        if to == at:
            return True
        await keys.press(*[DOWN if to > at else UP] * abs(to - at))
        await redrawn(keys, title, to)
    return False


def first(found: Counter[str]) -> str | None:
    return next(iter(found), None)


def marked_at(rows: list[tuple[bool, str]]) -> int | None:
    return next((i for i, (marked, _) in enumerate(rows) if marked), None)


async def redrawn(keys: TerminalKeys, title: str, to: int) -> None:
    """Wait until the step shows its mark on row `to`: a screen drawn between two of the keys
    pressed shows it on its way, and reading that one would press them again."""

    def moved(screen: bytes) -> bool:
        rows = picker_rows(screen, title)
        return rows is not None and marked_at(rows) == to

    await keys.until(moved, STEP_WAIT)
