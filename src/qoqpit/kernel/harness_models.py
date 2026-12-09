"""The models a harness's own login offers on one computer and account, read with the
harness's `ModelReader` and kept: read again when asked for and once old, a failed
reading not repeated sooner than `RETRY` unless asked for. Readings of one harness,
place and account wait for each other, so a reading asked for while another runs takes
that one's result."""

import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

import anyio

from qoqpit.kernel.harnesses import Harness, HarnessError, Model, ModelReader
from qoqpit.kernel.places import Place, PlaceError
from qoqpit.kernel.session_isolation import HOME_MARKER, isolated, require_proot

AGE = 3600.0
"""Seconds a reading is kept before it is read again."""
RETRY = 60.0
"""Seconds before a failed reading is tried again without being asked for."""
REASON_LENGTH = 200
NOT_FOUND = 127
"""The exit status of a shell that did not find the program it was asked to run."""

Key = tuple[str, str, bool]


@dataclass(frozen=True)
class ModelOffer:
    models: Sequence[Model] = ()
    reason: str | None = None
    """Why the models could not be read; only the harness's default model is offered."""


@dataclass(frozen=True)
class Reading:
    offer: ModelOffer
    at: float


@dataclass
class HarnessModels:
    clock: Callable[[], float] = time.monotonic
    kept: dict[Key, Reading] = field(default_factory=dict)
    locks: dict[Key, anyio.Lock] = field(default_factory=dict)

    async def offer(
        self, harness: Harness, place: Place, *, proot: bool = False, fresh: bool = False
    ) -> ModelOffer:
        """The models the harness offers in the place, in PRoot when `proot`; read again
        when `fresh`, unless a reading began while this one waited."""
        reader = harness.capabilities.model_reader
        if reader is None:
            return ModelOffer(harness.capabilities.models)
        key = (harness.id, place.id, proot)
        asked = self.clock()
        async with self.locks.setdefault(key, anyio.Lock()):
            kept = self.kept.get(key)
            if kept is not None and (kept.at > asked or (not fresh and self.young(kept))):
                return kept.offer
            offer = await read(reader, harness, place, proot=proot)
            self.kept[key] = Reading(offer, self.clock())
            return offer

    def young(self, reading: Reading) -> bool:
        limit = AGE if reading.offer.reason is None else RETRY
        return self.clock() - reading.at < limit


async def read(reader: ModelReader, harness: Harness, place: Place, *, proot: bool) -> ModelOffer:
    command = tuple(reader.command)
    try:
        if proot:
            await require_proot(place, harness)
            home = await place.prepare(f"models-{harness.id}-proot", {HOME_MARKER: b""})
            command = isolated(command, home)
        folder = await place.prepare(f"models-{harness.id}", {})
        result = await place.run(command, reader.time_limit, folder)
    except (OSError, PlaceError, HarnessError) as error:
        return failed(str(error) or type(error).__name__)
    if result.timed_out:
        return failed(f"{harness.name} did not list its models in {reader.time_limit:g} seconds")
    if result.exit_code == NOT_FOUND:
        return failed(f"{reader.command[0]} is not installed there, which reading the models needs")
    if result.exit_code != 0:
        lines = result.stderr.decode(errors="replace").strip().splitlines()
        return failed(lines[-1] if lines else f"{harness.name} ended with {result.exit_code}")
    try:
        return ModelOffer(tuple(reader.models(result.stdout)))
    except ValueError as error:
        return failed(str(error))


def failed(reason: str) -> ModelOffer:
    return ModelOffer((), " ".join(reason.split())[:REASON_LENGTH])
