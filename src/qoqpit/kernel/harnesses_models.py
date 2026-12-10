"""Models and model-reading types for harnesses.

Import from ``harnesses.py`` for the public API; this module exists only to keep
``harnesses.py`` under the project's 500-line limit.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass


@dataclass(frozen=True)
class Model:
    id: str
    """The model's id as the harness is given it."""
    name: str
    """One line for people."""
    resolved: str | None = None
    """The model the replies name for this id, when the harness knows it and it differs,
    such as an alias's model or the model of a wider context window."""
    efforts: Sequence[str] = ()
    """The reasoning efforts the model takes, lowest first, as the harness names them
    (`high`); empty where the harness gives none."""


@dataclass(frozen=True)
class ModelReader:
    """How the kernel reads the models a harness's own login offers on one computer and
    account, for a harness whose models depend on them.

    The command runs in an empty folder of the place with the place's own environment, or
    in PRoot with the settings a new isolated session starts with. It must call no model,
    ask nothing, and leave no default model, trust decision or conversation behind. It
    exits 0 with output that `models` turns into the models, in the harness's own order,
    raising ValueError with a reason safe to show the person when it cannot; on another
    exit status the last line of its error output is the reason.
    """

    command: Sequence[str]
    models: Callable[[bytes], Sequence[Model]]
    time_limit: float = 30.0
