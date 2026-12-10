"""The endpoint a harness's program is pointed at: the vendor it speaks and the environment
variables it reads the address and the key from."""

from dataclasses import dataclass
from typing import Literal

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
