"""What the API says of the changes a running session makes for itself
(`kernel.sessions.changes|change|withdrawChange`), and the words said of them."""

from datetime import datetime
from typing import Literal

from pydantic import Field

from qoqpit.kernel.api.table import INVALID_PARAMS, ApiModel, RpcError
from qoqpit.kernel.harnesses import ChangeKind

KINDS: tuple[ChangeKind, ...] = ("model", "effort", "compact", "compaction")
WORDS = {"model": "Model", "effort": "Reasoning effort", "compact": "Auto-compact"}
EFFORTS = {"xhigh": "Extra high"}
NOW, COMPACT_NOW = "now", "Compact now"
MAKING = "The agent is making it now."
COMPACTING = "The agent is compacting the conversation."
THOUSAND, MILLION = 1000, 1_000_000


def effort_label(effort: str) -> str:
    return EFFORTS.get(effort, effort[:1].upper() + effort[1:])


def compact_label(size: str) -> str:
    return "Auto" if size == "auto" else size.upper() if size.endswith("m") else size


def tokens(count: int) -> str:
    """A token count as people read it: `950`, `41.4k`, `1.2M`."""
    if count < THOUSAND:
        return str(count)
    if count < MILLION:
        return f"{count / THOUSAND:.1f}".removesuffix(".0") + "k"
    return f"{count / MILLION:.2f}".rstrip("0").removesuffix(".") + "M"


class SessionKey(ApiModel):
    id: str


class ChangeRequest(ApiModel):
    id: str
    kind: ChangeKind
    value: str
    """A model's id, an effort as the harness names it, an auto-compact size, or `now` for
    a compaction."""


class ChangeKey(ApiModel):
    id: str
    kind: ChangeKind


class WaitingChange(ApiModel):
    kind: ChangeKind
    value: str
    label: str
    at: datetime
    reason: str
    """Why it still waits, or, for the change being made, what the agent does."""


class ChangeDone(ApiModel):
    kind: ChangeKind
    value: str
    label: str
    outcome: Literal["applied", "refused", "failed"]
    reason: str | None
    """Why it was not applied, as the harness or the kernel says."""
    at: datetime
    before: int | None = Field(default=None, exclude_if=lambda value: value is None)
    """For a compaction, the tokens the conversation held before it, when the harness says."""
    after: int | None = Field(default=None, exclude_if=lambda value: value is None)
    """For a compaction, the tokens it left, when the harness says."""


class ChangesState(ApiModel):
    id: str
    waiting: list[WaitingChange]
    """The changes that wait, the oldest first; at most one of each kind."""
    making: WaitingChange | None = None
    """The change the agent is making now, such as a compaction under way; it is among
    `waiting` until it is made."""
    last: ChangeDone | None
    """The newest change that was made, refused or failed."""


class ChangeModel(ApiModel):
    id: str
    name: str
    efforts: list[str]
    """The efforts it takes, lowest first; empty where the harness gives none."""


class ChangeChoice(ApiModel):
    value: str
    label: str


class ChangeOptions(ChangesState):
    kinds: list[ChangeKind]
    """What the person can change now; empty when nothing."""
    reason: str | None
    """Why nothing can be changed now."""
    models: list[ChangeModel]
    models_reason: str | None
    """Why the models could not be read."""
    model: str | None
    """The offered model in use, by its id, when known."""
    efforts: list[ChangeChoice]
    """The efforts offered while the model in use is not known."""
    effort: str | None
    """The effort of the newest reply, when known."""
    compact: list[ChangeChoice]
    compact_kept: bool
    """Whether the harness also keeps a size it is given for that model on that computer and
    account, past the session."""


class ChangeAnswer(ApiModel):
    outcome: Literal["applied", "waiting", "refused", "failed"]
    reason: str | None
    state: ChangesState


def said(done: ChangeDone, kept: str | None) -> str:
    """The chat's notice of a change made, refused or failed."""
    if done.kind == "compaction":
        if done.outcome != "applied":
            return f"The conversation was not compacted: {done.reason or 'the outcome is unclear'}"
        if done.before is not None and done.after is not None:
            sizes = f"{tokens(done.before)} to {tokens(done.after)}"
            return f"Compacted the conversation from {sizes} tokens."
        return "Compacted the conversation."
    word = WORDS[done.kind]
    if done.outcome == "applied":
        return f"{word} set to {done.label}{f'. {kept}' if kept else ' for this session.'}"
    return f"{word} was not set to {done.label}: {done.reason or 'the outcome is unclear'}"


def not_offered(params: ChangeRequest, offered: list[str]) -> RpcError:
    data = {"kind": params.kind, "value": params.value, "offered": offered}
    return RpcError(INVALID_PARAMS, "Not offered for this session", data)
