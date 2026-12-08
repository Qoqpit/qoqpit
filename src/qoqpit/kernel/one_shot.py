"""One short question a harness's smallest model answers without a session
(`Capabilities.one_shot`); `harness_questions.py` asks it."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from qoqpit.kernel.harnesses import Usage


@dataclass(frozen=True)
class OneShotAnswer:
    text: str
    """The model's words."""
    usage: "Usage | None" = None
    """The tokens of the answer, when the harness's program reports them."""
    cost: float | None = None
    """What the answer cost in dollars, as the harness's program reported it."""


@dataclass(frozen=True)
class OneShot:
    """How the kernel asks the harness's smallest model one question with a short text
    answer, under a session's own login in its place, or in PRoot with its home.

    The command runs in a private folder of the place that holds `instructions.txt`,
    what the model is told to do, and `question.txt`, what it is asked, with the place's
    own environment. It must use no tool, run no hook, read no memory or project file,
    keep no session or history, change no setting or trust decision, and ask nothing.
    It exits 0 with output that `answer` turns into the answer, raising ValueError with
    a reason when it cannot; on another exit status the last line of its error output
    is the reason.
    """

    command: Sequence[str]
    answer: Callable[[bytes], "OneShotAnswer"]
    time_limit: float = 60.0
