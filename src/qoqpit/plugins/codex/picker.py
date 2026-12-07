"""Follow a model picker opened by a specific chat submission."""

import re
from collections import Counter
from collections.abc import Awaitable, Callable
from typing import Any

import anyio

from qoqpit.plugin_api import InputPosition, WaitingInput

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
        self,
        snapshot: Callable[[], Awaitable[bytes]],
        lines: Callable[[bytes], list[str]],
        timeout: float,
    ) -> None:
        self.snapshot, self.lines, self.timeout = snapshot, lines, timeout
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
