"""One question to a harness's smallest model through its `OneShot`, in a place under the
account's own login, or in PRoot with a session's home. The question is written to a
private folder of the place, which is removed once the answer is in."""

from dataclasses import dataclass
from typing import TYPE_CHECKING

import anyio

from qoqpit.kernel.harnesses import Harness, HarnessError
from qoqpit.kernel.one_shot import OneShotAnswer
from qoqpit.kernel.places import Place, PlaceError
from qoqpit.kernel.session_isolation import isolated

if TYPE_CHECKING:
    from qoqpit.kernel.session_records import SessionRecord
    from qoqpit.kernel.sessions import Sessions

INSTRUCTIONS = "instructions.txt"
QUESTION = "question.txt"


@dataclass(frozen=True)
class Question:
    instructions: str
    """What the model is told to do."""
    text: str
    """What it is asked."""


async def ask(
    harness: Harness,
    place: Place,
    launch: str,
    question: Question,
    *,
    home: str | None = None,
) -> OneShotAnswer:
    """The answer, or HarnessError with the reason it could not be had."""
    one_shot = harness.capabilities.one_shot
    if one_shot is None:
        raise HarnessError(f"{harness.name} cannot be asked a question")
    command = tuple(one_shot.command) if home is None else isolated(one_shot.command, home)
    files = {INSTRUCTIONS: question.instructions.encode(), QUESTION: question.text.encode()}
    try:
        folder = await place.prepare(launch, files)
        try:
            result = await place.run(command, one_shot.time_limit, folder)
        finally:
            with anyio.CancelScope(shield=True):
                await place.discard(launch)
    except (OSError, PlaceError) as error:
        raise HarnessError(str(error) or type(error).__name__) from error
    if result.timed_out:
        raise HarnessError(f"{harness.name} did not answer in {one_shot.time_limit:g} seconds")
    if result.exit_code != 0:
        lines = result.stderr.decode(errors="replace").strip().splitlines()
        raise HarnessError(lines[-1] if lines else f"{harness.name} ended with {result.exit_code}")
    try:
        return one_shot.answer(result.stdout)
    except ValueError as error:
        raise HarnessError(str(error)) from error


async def ask_for(
    sessions: "Sessions", record: "SessionRecord", launch: str, question: Question
) -> OneShotAnswer:
    """The answer of the session's harness, asked in the place its agent runs in, else its
    own, or in PRoot with its home; HarnessError with the reason it could not be had."""
    available = sessions.sources.available(record)
    if isinstance(available, str):
        raise HarnessError(available)
    harness, place = available
    live = sessions.live.get(record.id)
    if live is not None and live.place is not None:
        place = live.place
    home = record.proot_home if record.run_in_proot else None
    if record.run_in_proot and home is None:
        raise HarnessError("the session's PRoot home is not ready")
    return await ask(harness, place, launch, question, home=home)
