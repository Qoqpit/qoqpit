import hashlib
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from qoqpit.kernel.api.schema import breaking_changes, openrpc
from qoqpit.kernel.api.table import ApiModel, NoParams
from qoqpit.kernel.cli import started_kernel
from qoqpit.kernel.core import Kernel, Pinged

SCHEMA = Path(__file__).parents[1] / "schema"
SNAPSHOT = SCHEMA / "openrpc-v1.json"
RELEASED = {
    "openrpc-v1.json": "b97a2ad6b7eaf72f0717226bce49b3adaa7b1dff34e9284fd6c03c81f3078f4a",
}
"""The schema of each release, as released: fixed here, so regenerating the snapshot
cannot move it. A release adds its file to `schema/released/` and its hash here."""


def released(name: str = "openrpc-v1.json") -> Any:
    return json.loads((SCHEMA / "released" / name).read_text())


@pytest.mark.anyio
async def test_discovery_lists_every_method_and_event_topic() -> None:
    kernel = Kernel()
    discovered = await kernel.call("rpc.discover")

    assert [method["name"] for method in discovered["methods"]] == sorted(kernel.table.methods)
    topics = discovered["x-events"]["topics"]
    assert [topic["name"] for topic in topics] == sorted(kernel.table.topics)
    assert discovered["openrpc"] == "1.3.2"
    assert discovered["info"]["version"] == "v1"


@pytest.mark.anyio
async def test_the_committed_snapshot_equals_the_schema() -> None:
    published = openrpc((await started_kernel()).table)

    assert json.loads(SNAPSHOT.read_text()) == published, (
        "regenerate it with: uv run qoqpit schema > schema/openrpc-v1.json"
    )


def test_the_schema_command_prints_the_snapshot_and_runs_no_agent(tmp_path: Path) -> None:
    """`qoqpit schema` starts no harness's program: neither to read its models nor anything
    else, however often it runs."""
    programs, calls = tmp_path / "programs", tmp_path / "calls"
    programs.mkdir()
    for name in ("claude", "codex", "copilot"):
        program = programs / name
        program.write_text(f'#!/bin/sh\necho "{name} $*" >> {calls}\nexit 1\n')
        program.chmod(0o700)
    environment = {
        "PATH": f"{programs}:/usr/bin:/bin",
        "HOME": str(tmp_path / "home"),
        "QOQPIT_HOME": str(tmp_path / "qoqpit"),
        "LANG": "C.UTF-8",
    }

    for _ in range(3):
        printed = subprocess.run(
            [sys.executable, "-m", "qoqpit", "schema"],
            env=environment,
            capture_output=True,
            check=True,
            timeout=60,
        ).stdout
        assert printed == SNAPSHOT.read_bytes()
    assert not calls.exists()


def test_released_schemas_are_never_changed() -> None:
    files = {path.name: path for path in (SCHEMA / "released").iterdir()}

    assert files.keys() == RELEASED.keys()
    for name, digest in RELEASED.items():
        assert hashlib.sha256(files[name].read_bytes()).hexdigest() == digest, name


@pytest.mark.anyio
@pytest.mark.parametrize("name", sorted(RELEASED))
async def test_the_schema_keeps_every_released_method_and_event(name: str) -> None:
    published = openrpc((await started_kernel()).table)

    assert breaking_changes(released(name), published) == []


class Info(ApiModel):
    name: str


class WithRequired(ApiModel):
    message: str = "ping"
    loud: bool


class WithOptional(ApiModel):
    message: str = "ping"
    loud: bool = False


class Fewer(ApiModel):
    name: str
    version: str


def test_removing_a_method_breaks() -> None:
    kernel = Kernel()
    del kernel.table.methods["kernel.info"]

    assert breaking_changes(released(), openrpc(kernel.table)) == ["method kernel.info was removed"]


def test_adding_a_required_parameter_breaks() -> None:
    kernel = Kernel()
    del kernel.table.methods["kernel.ping"]

    @kernel.table.namespace("kernel").method("ping")
    async def ping(_params: WithRequired) -> Pinged:
        return Pinged(sequence=0)

    assert breaking_changes(released(), openrpc(kernel.table)) == [
        "method kernel.ping no longer accepts the params it accepted"
    ]


def test_adding_an_optional_parameter_is_allowed() -> None:
    kernel = Kernel()
    del kernel.table.methods["kernel.ping"]

    @kernel.table.namespace("kernel").method("ping")
    async def ping(_params: WithOptional) -> Pinged:
        return Pinged(sequence=0)

    assert breaking_changes(released(), openrpc(kernel.table)) == []


def test_dropping_a_result_field_breaks() -> None:
    kernel = Kernel()
    del kernel.table.methods["kernel.info"]

    @kernel.table.namespace("kernel").method("info")
    async def info(_params: NoParams) -> Fewer:
        return Fewer(name="qoqpit", version="0")

    assert breaking_changes(released(), openrpc(kernel.table)) == [
        "method kernel.info changed its result"
    ]


def test_removing_an_event_topic_breaks() -> None:
    kernel = Kernel()
    del kernel.table.topics["kernel.ping"]

    assert breaking_changes(released(), openrpc(kernel.table)) == [
        "event topic kernel.ping was removed"
    ]


def test_adding_a_method_is_allowed() -> None:
    kernel = Kernel()

    @kernel.table.namespace("kernel").method("hello")
    async def hello(_params: NoParams) -> Info:
        return Info(name="hello")

    assert breaking_changes(released(), openrpc(kernel.table)) == []


def nested_table(inner: type[ApiModel]) -> Kernel:
    """A kernel with a method whose params and result hold `inner` inside a list."""

    class Holder(ApiModel):
        items: list[inner]  # type: ignore[valid-type]  # a model made for the test

    kernel = Kernel()

    @kernel.table.namespace("example").method("hold")
    async def hold(params: Holder) -> Holder:
        return params

    return kernel


def inner_model(field: type) -> type[ApiModel]:
    class Inner(ApiModel):
        value: field  # type: ignore[valid-type]  # a model made for the test

    return Inner


def test_a_change_inside_a_model_behind_the_same_reference_breaks() -> None:
    before = openrpc(nested_table(inner_model(str)).table)
    after = openrpc(nested_table(inner_model(int)).table)
    hold = next(method for method in after["methods"] if method["name"] == "example.hold")

    assert hold["params"][0]["schema"]["items"] == {"$ref": "#/components/schemas/Inner"}
    assert breaking_changes(before, after) == [
        "method example.hold no longer accepts the params it accepted",
        "method example.hold changed its result",
    ]
    assert breaking_changes(before, openrpc(nested_table(inner_model(str)).table)) == []
