"""Only a confirmed Ona create leaves a kept record for later preparation."""

import json
from pathlib import Path
from typing import Any

import pytest

from qoqpit.kernel import data
from tests.ona_place import CREATED, NEW, PROVIDER, OnaStandIn, configured
from tests.sessions import refusal

pytestmark = pytest.mark.anyio


def registry(ona: OnaStandIn) -> Path:
    return ona.data / "qoqpit" / "plugin-data" / PROVIDER / "kept" / "created-machines.json"


async def create(ona: OnaStandIn) -> None:
    result = await ona.kernel.call(
        "kernel.places.create", {"provider": PROVIDER, "name": "Disposable fixture"}
    )
    assert result["id"] == CREATED


async def test_a_confirmed_create_keeps_its_id_beside_other_accounts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with configured(tmp_path / "ona", None, monkeypatch) as ona:
        path = registry(ona)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('{"an-older-account": ["00000000-0000-4000-8000-000000000033"]}')
        await create(ona)
        saved = json.loads(path.read_bytes())
    assert saved.pop("an-older-account") == ["00000000-0000-4000-8000-000000000033"]
    assert list(saved.values()) == [[NEW]]


async def test_a_create_preserves_an_unreadable_registry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with configured(tmp_path / "ona", None, monkeypatch) as ona:
        path = registry(ona)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b'{"should stay partial": ')
        await create(ona)
        assert path.read_bytes() == b'{"should stay partial": '


async def test_a_create_still_returns_the_id_when_its_proof_cannot_be_written(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with configured(tmp_path / "ona", None, monkeypatch) as ona:
        path = registry(ona)
        attempts: list[Path] = []
        original = data.write_json

        def fail_registry_write(destination: Path, content: dict[str, Any]) -> None:
            if destination == path:
                attempts.append(destination)
                raise OSError("the fixture could not write the create proof")
            original(destination, content)

        monkeypatch.setattr(data, "write_json", fail_registry_write)
        await create(ona)
        assert attempts == [path]
        assert not path.exists()


async def test_a_create_without_one_confirmed_id_leaves_no_proof(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with configured(tmp_path / "ona", None, monkeypatch) as ona:
        ona.change(ambiguousCreate=True)
        failure = await refusal(
            ona.kernel,
            "kernel.places.create",
            {"provider": PROVIDER, "name": "Ambiguous fixture"},
        )
        assert "did not return one environment ID" in failure.data["reason"]
        path = registry(ona)
        assert not path.exists()
