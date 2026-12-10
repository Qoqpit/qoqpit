"""The kinds of endpoint a model source can be, and what each implies: the address where it
is fixed, the variables each harness's program reads the address and the key from, and
where and how the endpoint lists its models. Reading that list also tests the key."""

import json
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Literal

TIMEOUT = 3.0
"""Seconds the endpoint has to answer."""
REFUSED = (401, 403)
MISSING = 404
ANTHROPIC_VERSION = "2023-06-01"

Listing = Literal["anthropic", "openai"]


@dataclass(frozen=True)
class Variables:
    """The variables a harness's program reads the address and the key from, and what is
    added to the address for it, such as `/v1`."""

    address: str
    key: str
    suffix: str = ""


@dataclass(frozen=True)
class Kind:
    label: str
    address: str = ""
    """The address where the kind fixes it; empty where it is typed."""
    providers: frozenset[str] = frozenset()
    """The endpoint providers it speaks, by the harness's own description of its program;
    empty for every harness, with no variables of its own."""
    gateway: bool = False
    """Whether it is a gateway, reached with a token and perhaps a path after the address."""
    listing: Listing = "openai"
    models: str = "/models"
    """Where its list of models is, after the address."""


ANTHROPIC = frozenset({"anthropic"})
OPENAI = frozenset({"openai"})
KINDS = {
    "": Kind("Another endpoint: name its variables under Advanced"),
    "anthropic": Kind(
        "Anthropic API",
        "https://api.anthropic.com",
        ANTHROPIC,
        listing="anthropic",
        models="/v1/models",
    ),
    "openai": Kind("OpenAI API", "https://api.openai.com/v1", OPENAI),
    "gateway": Kind(
        "AI gateway or LiteLLM proxy",
        providers=ANTHROPIC | OPENAI,
        gateway=True,
        models="/v1/models",
    ),
    "anthropic-kind": Kind(
        "Another address of the Anthropic kind",
        providers=ANTHROPIC,
        listing="anthropic",
        models="/v1/models",
    ),
    "openai-kind": Kind("Another address of the OpenAI kind", providers=OPENAI),
}


class ListingError(Exception):
    """Why the endpoint's list of models could not be read, in plain words; `answered` when
    the endpoint answered at all."""

    def __init__(self, text: str, *, answered: bool) -> None:
        super().__init__(text)
        self.answered = answered


def read_models(kind: Kind, address: str, key: str) -> list[tuple[str, str]]:
    """The endpoint's models, each its id and name, read with the key. Raises ListingError."""
    url = address.rstrip("/") + kind.models
    headers = (
        {"x-api-key": key, "anthropic-version": ANTHROPIC_VERSION}
        if kind.listing == "anthropic"
        else {"Authorization": f"Bearer {key}"}
    )
    request = urllib.request.Request(url, headers=headers)  # noqa: S310 - the source allows only http and https
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as answer:  # noqa: S310 - as above
            body = answer.read()
    except urllib.error.HTTPError as error:
        error.close()
        raise ListingError(_refusal(error.code, url), answered=True) from None
    except (urllib.error.URLError, OSError) as error:
        why = getattr(error, "reason", error)
        raise ListingError(
            f"The address cannot be reached: {why}. Check the address.", answered=False
        ) from None
    try:
        entries = json.loads(body)["data"]
        return [(str(each["id"]), str(each.get("display_name") or each["id"])) for each in entries]
    except (ValueError, KeyError, TypeError):
        raise ListingError(
            f"The endpoint answered at {url}, but not with a list of models.", answered=True
        ) from None


def _refusal(status: int, url: str) -> str:
    if status in REFUSED:
        return f"The endpoint refused the key (HTTP {status}). Check the key."
    if status == MISSING:
        return f"The endpoint answers, but lists no models at {url}."
    return f"The endpoint answered HTTP {status} at {url}. Check the address, or try later."
