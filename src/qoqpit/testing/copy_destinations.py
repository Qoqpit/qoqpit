"""An in-memory copy destination and the contract shared by copy plugins."""

from collections.abc import Callable
from dataclasses import replace
from pathlib import PurePosixPath
from uuid import uuid4

import pytest

from qoqpit.kernel.agent_kinds import ID
from qoqpit.kernel.copy_destinations import (
    BeforeKeep,
    CopyChangedError,
    CopyDestination,
    CopyError,
    CopyFile,
    CopyHead,
    CopySnapshot,
)


class FakeCopies:
    id = "fake-copy"

    def __init__(self, address: Callable[[], str]) -> None:
        self._address = address
        self.copies: dict[str, tuple[CopyHead, CopySnapshot]] = {}

    @property
    def address(self) -> str:
        return self._address()

    def check_address(self, address: str) -> None:
        if not address:
            raise CopyError("Choose a copy address.")

    async def latest(self, address: str) -> CopyHead | None:
        current = self.copies.get(address)
        return None if current is None else current[0]

    async def read(self, address: str, *, expected: CopyHead) -> CopySnapshot:
        if await self.latest(address) != expected or address not in self.copies:
            raise CopyChangedError("The copy changed.")
        snapshot = self.copies[address][1]
        return replace(snapshot, files=dict(snapshot.files))

    async def keep(
        self,
        address: str,
        snapshot: CopySnapshot,
        *,
        expected: CopyHead | None,
        before_keep: BeforeKeep | None = None,
    ) -> CopyHead:
        if await self.latest(address) != expected or (
            expected is not None and snapshot.installation != expected.installation
        ):
            raise CopyChangedError("The copy changed.")
        if expected is not None and self.copies[address][1] == snapshot:
            return expected
        head = CopyHead(uuid4().hex, snapshot.installation)
        if before_keep is not None:
            await before_keep(head)
            if await self.latest(address) != expected:
                raise CopyChangedError("The copy changed.")
        self.copies[address] = head, replace(snapshot, files=dict(snapshot.files))
        return head


class CopyDestinationContract:
    @pytest.fixture
    def destination(self) -> CopyDestination:
        raise NotImplementedError("a subclass names an empty destination in this fixture")

    def test_follows_the_protocol(self, destination: CopyDestination) -> None:
        assert isinstance(destination, CopyDestination)
        assert ID.fullmatch(destination.id)
        assert destination.address

    @pytest.mark.anyio
    async def test_only_the_current_installation_can_keep_the_next_revision(
        self, destination: CopyDestination
    ) -> None:
        address = destination.address
        assert await destination.latest(address) is None
        data = PurePosixPath("settings.json")
        first = CopySnapshot(uuid4().hex, {data: CopyFile(b'{"first":true}\n')})
        initial = await destination.keep(address, first, expected=None)
        assert initial.installation == first.installation
        assert await destination.latest(address) == initial
        assert await destination.read(address, expected=initial) == first
        assert await destination.keep(address, first, expected=initial) == initial

        foreign = replace(first, installation=uuid4().hex)
        with pytest.raises(CopyChangedError):
            await destination.keep(address, foreign, expected=initial)
        second = replace(first, files={data: CopyFile(b'{"second":true}\n')})
        announced: list[CopyHead] = []

        async def before_keep(head: CopyHead) -> None:
            assert await destination.latest(address) == initial
            announced.append(head)

        head = await destination.keep(address, second, expected=initial, before_keep=before_keep)
        assert head.revision != initial.revision
        assert head.installation == first.installation
        assert announced == [head]
        assert await destination.read(address, expected=head) == second
        with pytest.raises(CopyChangedError):
            await destination.read(address, expected=initial)
        for stale in (None, initial):
            with pytest.raises(CopyChangedError):
                await destination.keep(address, first, expected=stale)
        assert await destination.latest(address) == head

    @pytest.mark.anyio
    async def test_a_writer_cannot_publish_after_another_writer_moves_the_copy(
        self, destination: CopyDestination
    ) -> None:
        address = destination.address
        data = PurePosixPath("settings.json")
        initial = CopySnapshot(uuid4().hex, {data: CopyFile(b'{"theme":"system"}\n')})
        head = await destination.keep(address, initial, expected=None)
        candidate = replace(initial, files={data: CopyFile(b'{"theme":"light"}\n')})
        competing = replace(initial, files={data: CopyFile(b'{"theme":"dark"}\n')})
        published: list[CopyHead] = []

        async def advance(_proposed: CopyHead) -> None:
            published.append(await destination.keep(address, competing, expected=head))

        with pytest.raises(CopyChangedError):
            await destination.keep(address, candidate, expected=head, before_keep=advance)

        [competing_head] = published
        assert await destination.latest(address) == competing_head
        assert await destination.read(address, expected=competing_head) == competing

    @pytest.mark.anyio
    async def test_a_revision_cannot_be_read_or_replaced_with_another_identity(
        self, destination: CopyDestination
    ) -> None:
        address = destination.address
        file = PurePosixPath("settings.json")
        original = CopySnapshot(uuid4().hex, {file: CopyFile(b'{"theme":"system"}\n')})
        head = await destination.keep(address, original, expected=None)
        foreign = CopySnapshot(uuid4().hex, {file: CopyFile(b'{"theme":"dark"}\n')})
        advertised = replace(head, installation=foreign.installation)

        with pytest.raises(CopyChangedError):
            await destination.read(address, expected=advertised)
        with pytest.raises(CopyChangedError):
            await destination.keep(address, foreign, expected=advertised)

        assert await destination.latest(address) == head
        assert await destination.read(address, expected=head) == original
