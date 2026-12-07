"""Claude Code's own models: the rows of its `/model` picker as its print mode's `initialize`
answer gives them, named as a person reads them, and read through the public API with the
stand-in on the local place, in PRoot too, leaving the account's settings as they were."""

import json
from typing import Any

import pytest

from qoqpit.kernel.api.table import INVALID_PARAMS
from qoqpit.kernel.core import Kernel
from qoqpit.kernel.harnesses import Model
from tests import claude_stand_in as claude_fixture
from tests.claude_code import claude_code, load
from tests.sessions import refusal
from tests.test_claude_code_local import Machine, machine
from tests.test_claude_code_local import pytestmark as claude_marks
from tests.test_codex_local import call, state

pytestmark = claude_marks
claude_machine = machine
MODELS = load("models")
PROOT = '#!/bin/sh\nshift 2\nif [ "$1" = -w ]; then cd "$2" || exit 1; shift 2; fi\nexec "$@"\n'


def models(rows: object) -> tuple[Model, ...]:
    reader = claude_code().capabilities.model_reader
    assert reader is not None
    return tuple(reader.models(json.dumps(rows).encode()))


def test_the_picker_s_rows_give_the_ids_they_name_and_the_names_a_person_reads() -> None:
    assert models(claude_fixture.model_rows()) == (
        Model("claude-opus-5-5[1m]", "Opus 5.5", "claude-opus-5-5"),
        Model("claude-sonnet-5-5[1m]", "Sonnet 5.5", "claude-sonnet-5-5"),
        Model("claude-opus-4-8[1m]", "Opus 4.8", "claude-opus-4-8"),
    )


def test_rows_named_by_family_take_their_description_s_name_and_claude_code_s_value() -> None:
    assert models(claude_fixture.model_rows(claude_fixture.FAMILY_ROWS)) == (
        Model("opus", "Opus 5.5", "claude-opus-5-5"),
        Model("haiku", "Haiku 5.5", "claude-haiku-5-5"),
    )


def test_a_row_s_marks_and_a_repeated_row_are_left_out() -> None:
    rows = [
        {"value": "claude-x-1", "displayName": "X 1 (current) ✔", "resolvedModel": "claude-x-1"},
        {"value": "claude-x-1", "displayName": "X again", "description": None},
    ]

    assert models(rows) == (Model("claude-x-1", "X 1"),)


def test_a_row_s_effort_levels_are_the_efforts_its_model_takes() -> None:
    levels = ["low", "medium", "high", "max", 3]
    rows = [{"value": "claude-x-1", "displayName": "X 1", "supportedEffortLevels": levels}]

    assert models(rows) == (Model("claude-x-1", "X 1", efforts=("low", "medium", "high", "max")),)


@pytest.mark.parametrize(
    ("output", "reason"),
    [
        (b"Claude Code 9 says hello", MODELS.UNREADABLE),
        (b"null", MODELS.UNKNOWN),
        (b'{"models": []}', MODELS.UNKNOWN),
        (b'[{"id": "claude-opus-5-5", "name": "Opus"}]', MODELS.UNKNOWN),
    ],
    ids=["not-json", "no-models", "not-a-list", "unknown-rows"],
)
def test_an_answer_in_a_form_qoqpit_does_not_know_is_explained(output: bytes, reason: str) -> None:
    reader = claude_code().capabilities.model_reader
    assert reader is not None
    with pytest.raises(ValueError, match=f"^{reason}$"):
        reader.models(output)


async def own_models(kernel: Kernel, **params: object) -> dict[str, Any]:
    query = {"harness": "claude-code", "place": "local"} | params
    listed = await kernel.call("kernel.modelSources.list", query)
    own: dict[str, Any] = next(s for s in listed["sources"] if s["id"] == "own")
    return own


async def test_the_public_api_reads_the_picker_and_starts_with_its_model_leaving_the_settings(
    claude_machine: Machine,
) -> None:
    machine = claude_machine
    before = machine.digest()
    params = {"harness": "claude-code", "place": "local", "folder": str(machine.work)}
    kernel = Kernel(machine.data)
    async with kernel.running():
        own = await own_models(kernel)
        again = await own_models(kernel)
        unknown = await refusal(
            kernel, "kernel.sessions.create", params | {"model": "claude-sonnet-9"}
        )
        created = await call(
            kernel, "kernel.sessions.create", **params, model="claude-sonnet-5-5[1m]"
        )
        await state(kernel, created["id"], "idle")
        await call(kernel, "kernel.sessions.end", id=created["id"])

    assert own["models"] == [
        {"id": "claude-opus-5-5[1m]", "name": "Opus 5.5"},
        {"id": "claude-sonnet-5-5[1m]", "name": "Sonnet 5.5"},
        {"id": "claude-opus-4-8[1m]", "name": "Opus 4.8"},
    ]
    assert again == own
    assert "modelsReason" not in own
    assert (unknown.code, created["model"]) == (INVALID_PARAMS, "claude-sonnet-5-5[1m]")
    asked = json.loads((machine.home / ".claude-models-asked").read_text())
    assert asked[:2] == ["-p", "--input-format"]
    assert {"--no-session-persistence", '{"disableAllHooks": true}'} <= set(asked)
    assert machine.digest() == before
    assert not (machine.home / ".claude" / "projects").exists()


@pytest.mark.parametrize(
    ("fixture", "contents", "reason"),
    [
        (".fixture-models-closed", "", "Claude Code ended without listing its models"),
        (".fixture-models", '[{"label": "Opus"}]', MODELS.UNKNOWN),
    ],
    ids=["picker-does-not-open", "unknown-layout"],
)
async def test_a_picker_that_cannot_be_read_leaves_only_the_default_model_with_the_reason(
    claude_machine: Machine, fixture: str, contents: str, reason: str
) -> None:
    (claude_machine.home / fixture).write_text(contents)
    kernel = Kernel(claude_machine.data)
    async with kernel.running():
        own = await own_models(kernel)

    assert (own["models"], own["modelsReason"]) == ([], reason)


async def test_an_account_in_proot_has_its_own_list_read_for_that_account(
    claude_machine: Machine,
) -> None:
    proot = claude_machine.work.parent / "bin" / "proot"
    proot.write_text(PROOT)
    proot.chmod(0o700)
    kernel = Kernel(claude_machine.data)
    async with kernel.running():
        host = await own_models(kernel)
        isolated = await own_models(kernel, runInProot=True)

    assert host["models"][0] == {"id": "claude-opus-5-5[1m]", "name": "Opus 5.5"}
    opus, haiku = {"id": "opus", "name": "Opus 5.5"}, {"id": "haiku", "name": "Haiku 5.5"}
    assert isolated["models"] == [opus, haiku]
    assert "modelsReason" not in isolated
