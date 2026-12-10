"""What a harness can do, declared once: the endpoint its program speaks and the model
source's variables it reads, and what else a new or running session can ask of it."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from collections.abc import Sequence

    from qoqpit.kernel.harnesses import Changes, Login, Model, ModelReader
    from qoqpit.kernel.one_shot import OneShot
    from qoqpit.kernel.start_choices import StartChoices

EndpointProvider = Literal["anthropic", "openai", "github"]


@dataclass(frozen=True)
class Endpoint:
    """How a harness's program is pointed at a model source's API endpoint: the vendor it
    speaks and the environment variables it reads the address and the key from.

    A gateway may give the key in a variable of its own and may need a path after the
    address. A harness whose program has no address variable leaves `address` None.
    """

    provider: EndpointProvider
    """The API's vendor; a source's kind suits the harnesses whose endpoint speaks it."""
    address: str | None = None
    """The variable it reads an endpoint's address from; None where it has none."""
    key: str = ""
    """The variable it reads the key from."""
    gateway_key: str = ""
    """The variable it reads a gateway's key from, where that is not `key`."""
    gateway_suffix: str = ""
    """What a gateway's address needs after it for this harness, such as `/v1`."""


@dataclass(frozen=True)
class Capabilities:
    """What a harness can do, declared once."""

    terminal: bool
    """Whether its agent runs in a terminal a person can attach to."""
    resume: bool
    """Whether it can start a session from an earlier conversation."""
    reports_state: bool
    """Whether the harness itself reports its agent's state, rather than it being read
    off the agent's screen or files."""
    models: Sequence[Model] = ()
    login: Login | None = field(default=None, kw_only=True)
    model_reader: ModelReader | None = field(default=None, kw_only=True)
    """Reads the models of its own login on each computer and account, in place of
    `models`; the kernel checks a model against that reading before a launch."""
    stop_waiting_for_permission: bool = field(default=False, kw_only=True)
    """Whether Stop may request cancellation while a permission is pending."""
    workspace_trust_on_start: bool = field(default=False, kw_only=True)
    """Whether Start can express consent to trust the selected workspace."""
    changes: Changes | None = field(default=None, kw_only=True)
    """What its running sessions can change for themselves; None for nothing."""
    one_shot: OneShot | None = field(default=None, kw_only=True)
    """Asks its smallest model one question; without it, the kernel asks none."""
    start: StartChoices | None = field(default=None, kw_only=True)
    """What a new session can start with besides its model; None for nothing."""
    endpoint: Endpoint | None = field(default=None, kw_only=True)
    """The API endpoint its program reads the address and the key from, in the variables
    named there; None for a harness that takes none."""
