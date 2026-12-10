"""The copilot plugin's one short question: Copilot's cheapest listed model, asked in its prompt
mode under the account's own login with no tool and no conversation left behind, and its JSON
events read into the answer."""

import json
import os
import runpy
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from qoqpit.kernel.harnesses import Model, Usage
from qoqpit.kernel.plugins import BUILT_IN
from tests.copilot_stand_in import USAGE, event, stand_in

ONE_SHOT = runpy.run_path(str(BUILT_IN / "copilot" / "one_shot.py"))
CATALOG = runpy.run_path(str(BUILT_IN / "copilot" / "catalog.py"))
HAIKU = Model("claude-haiku-5.5", "Claude Haiku 5.5", efforts=("low", "medium"))
SONNET = Model("claude-sonnet-5.5", "Claude Sonnet 5.5", efforts=("low", "high"))


def priced(id: str, given: float, output: float, **entry: Any) -> dict[str, Any]:
    prices = {"inputPrice": given, "outputPrice": output, "cacheReadPrice": 1}
    return {"id": id, "name": id, "billing": {"tokenPrices": prices}, **entry}


def test_the_answer_is_the_main_agents_last_message_with_its_usage_record() -> None:
    record: dict[str, object] = {"usage": USAGE | {"model": "claude-haiku-5.5"}}
    output = b"".join(
        (
            event("session.start", {"selectedModel": "claude-haiku-5.5"}),
            event("assistant.message", {"content": "Looking"}, agent="helper"),
            event("assistant.message", {"messageId": "m-1", "content": "Release planning"}),
            event("assistant.message", {"messageId": "m-2", "content": ""}),
            b'{"type": "result", "exitCode": 0}\n\n',
            event("session.usage_record", record, "u-1"),
        )
    )

    answer = ONE_SHOT["one_shot"]([HAIKU], "claude-haiku-5.5").answer(output)

    assert answer.text == "Release planning"
    assert answer.usage == Usage("u-1", "claude-haiku-5.5", 10, 20, 30, 5)
    assert answer.cost is None


def test_an_error_gives_copilots_reason_and_other_output_none() -> None:
    one_shot = ONE_SHOT["one_shot"]([], None)
    failed = event("session.error", {"errorType": "query", "message": "Rate limit\nexceeded"})

    with pytest.raises(ValueError, match=r"^GitHub Copilot could not answer: Rate limit exceeded$"):
        one_shot.answer(failed)
    with pytest.raises(ValueError, match=r"^GitHub Copilot's answer could not be read$"):
        one_shot.answer(b'{"type": "result", "exitCode": 0}\nnot json\n')


def test_the_cheapest_usable_model_is_the_smallest() -> None:
    models = [
        {"id": "auto", "name": "Auto", "billing": {"discountPercent": 10}},
        priced("claude-sonnet-5.5", 200, 1000),
        priced("blocked", 1, 5, policy={"state": "disabled"}),
        priced("claude-haiku-5.5", 10, 50),
        priced("gpt-6-luna", 10, 50),
        priced("mai-flash", 5, 50),
    ]

    assert CATALOG["cheapest"]({"models": models}) == "mai-flash"
    assert CATALOG["cheapest"]({"models": models[:5]}) == "claude-haiku-5.5"
    assert CATALOG["cheapest"]({"models": models[:1]}) is None
    assert CATALOG["cheapest"]({}) is None


@pytest.mark.parametrize(
    ("smallest", "named"),
    [
        pytest.param("claude-haiku-5.5", ("claude-haiku-5.5", "low"), id="smallest"),
        pytest.param("gone", ("", ""), id="not-listed"),
        pytest.param(None, ("", ""), id="copilots-own"),
    ],
)
def test_the_smallest_model_is_asked_at_its_lowest_effort(
    smallest: str | None, named: tuple[str, str]
) -> None:
    one_shot = ONE_SHOT["one_shot"]([SONNET, HAIKU], smallest)

    assert tuple(one_shot.command[:3]) == ("python3", "-I", "-c")
    assert tuple(one_shot.command[4:]) == named


def test_the_asker_runs_copilot_without_tools_and_removes_its_conversation(
    tmp_path: Path,
) -> None:
    folder, programs, home = tmp_path / "asked", tmp_path / "bin", tmp_path / "home"
    for made in (folder, programs, home):
        made.mkdir()
    stand_in(programs)
    (folder / "instructions.txt").write_text("Name it.\n")
    (folder / "question.txt").write_text("What is the session about?")
    environment = {
        **os.environ,
        "PATH": f"{programs}{os.pathsep}{os.environ['PATH']}",
        "HOME": str(home),
        "GH_TOKEN": "classic-token",
    }
    environment.pop("COPILOT_HOME", None)

    done = subprocess.run(
        [sys.executable, "-I", "-c", ONE_SHOT["ASKER"], "claude-haiku-5.5", "low"],
        cwd=folder,
        env=environment,
        capture_output=True,
        check=False,
        timeout=30,
    )

    assert done.returncode == 0, done.stderr
    answer = ONE_SHOT["one_shot"]([HAIKU], "claude-haiku-5.5").answer(done.stdout)
    assert answer.text == "Release planning"
    assert answer.usage is not None
    assert answer.usage.model == "claude-haiku-5.5"
    noted = json.loads((home / ".copilot-question-asked").read_text())
    arguments = noted["arguments"]
    assert arguments[:2] == ["-p", "Name it.\n\nWhat is the session about?"]
    assert arguments[arguments.index("--model") + 1] == "claude-haiku-5.5"
    assert arguments[arguments.index("--reasoning-effort") + 1] == "low"
    assert arguments[arguments.index("--output-format") + 1] == "json"
    unwanted = ("--no-custom-instructions", "--disable-builtin-mcps", "--no-ask-user")
    assert {"--available-tools", "--sync-session=off", "--no-auto-update", *unwanted} <= set(
        arguments
    )
    assert arguments[arguments.index("--available-tools") + 1].startswith("--")
    assert (noted["spawn"], noted["folder"]) == ("0", str(folder))
    assert list((home / ".copilot" / "session-state").iterdir()) == []
