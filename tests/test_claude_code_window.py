"""The auto-compact window a Claude Code session runs with, read as Claude Code 2.1.339 reads
it: its environment, then `--autocompact`, then the first settings scope that names one, the
model's own entry before the one for every model; none on `auto`, NEVER with compaction off."""

import json
from typing import Any

import pytest

from tests.claude_code import load

CONTEXT = load("context")
MODEL = "claude-opus-5-5"


def found(
    *scopes: dict[str, Any], argv: tuple[str, ...] = (), **environment: str
) -> dict[str, Any]:
    texts = [json.dumps(scope) for scope in scopes]
    return {"argv": ["claude", *argv], "environment": environment, "settings": texts}


def window(settings: dict[str, Any]) -> int | None:
    result: int | None = CONTEXT.window(settings, f"{MODEL}[1m]")
    return result


@pytest.mark.parametrize(
    ("settings", "expected"),
    [
        (found(), None),
        (found({"autoCompactWindow": "auto"}), None),
        (found({"autoCompactWindow": 300_000}), 300_000),
        (found({"autoCompactWindow": 40_000}), 100_000),
        (found({"modelSettings": {MODEL: {"autoCompactWindow": 500_000}}}), 500_000),
        (found({"modelSettings": {"claude-sonnet-5-5": {"autoCompactWindow": 500_000}}}), None),
        (
            found(
                {"autoCompactWindow": 600_000, "modelSettings": {MODEL: {"autoCompactWindow": 1}}}
            ),
            100_000,
        ),
        (found({"autoCompactWindow": 700_000}, {"autoCompactWindow": 300_000}), 700_000),
        (found({}, {"autoCompactWindow": 300_000}), 300_000),
        (found({"autoCompactWindow": 300_000}, argv=("--autocompact", "400")), 400_000),
        (found(argv=("--autocompact=1m",)), 1_000_000),
        (found(argv=("--autocompact", "auto")), None),
        (found(argv=("--autocompact", "400")), 400_000),
        (
            found(argv=("--autocompact", "400"), CLAUDE_CODE_AUTO_COMPACT_WINDOW="250000"),
            250_000,
        ),
        (found(CLAUDE_CODE_AUTO_COMPACT_WINDOW="800k"), 800_000),
        (found(argv=("--autocompact", "400"), CLAUDE_CODE_AUTO_COMPACT_WINDOW="many"), 400_000),
        (found({"autoCompactWindow": 900_000}, CLAUDE_CODE_DISABLE_1M_CONTEXT="1"), 200_000),
        (found({"autoCompactWindow": 900_000}, DISABLE_AUTO_COMPACT="1"), CONTEXT.NEVER),
        (found({"autoCompactWindow": 900_000, "env": {"DISABLE_COMPACT": "true"}}), CONTEXT.NEVER),
        (found({"autoCompactWindow": 900_000}, DISABLE_AUTO_COMPACT="0"), 900_000),
    ],
)
def test_the_window_follows_claude_codes_own_order(
    settings: dict[str, Any], expected: int | None
) -> None:
    assert window(settings) == expected


def test_a_settings_scope_that_is_not_json_is_passed_over() -> None:
    settings = found({"autoCompactWindow": 300_000})
    settings["settings"].insert(0, "{not json")

    assert window(settings) == 300_000
