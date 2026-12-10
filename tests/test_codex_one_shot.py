"""The codex plugin's one short question: Codex's smallest listed model, asked by `codex exec`
under the account's own login with nothing kept, and its JSON events read into the answer."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from qoqpit.kernel.harnesses import Model, Usage
from tests.codex import codex, load, stand_in
from tests.codex_stand_in_exec import THREAD, events, failed, lines

ONE_SHOT = load("one_shot")
SOL = Model("gpt-6.2-sol", "GPT-6.2-Sol", efforts=("low", "medium", "high"))
LUNA = Model("gpt-6-luna", "GPT-6-Luna", efforts=("medium", "high"))
MINI = Model("gpt-5.1-codex-mini", "GPT-5.1-Codex-Mini")


def asked(tmp_path: Path, *named: str) -> tuple[subprocess.CompletedProcess[bytes], Path]:
    """Run the asker as the kernel does, in a folder with the instructions and the question,
    against the stand-in for Codex; the result and the home the stand-in notes it in."""
    folder, programs, home = tmp_path / "asked", tmp_path / "bin", tmp_path / "codex-home"
    for made in (folder, programs, home):
        made.mkdir(exist_ok=True)
    stand_in(programs)
    (folder / "instructions.txt").write_text("Name it.\nIn „three” words.")
    (folder / "question.txt").write_text("What is the session about?")
    path = f"{programs}{os.pathsep}{os.environ['PATH']}"
    done = subprocess.run(
        [sys.executable, "-I", "-c", ONE_SHOT.ASKER, *named],
        cwd=folder,
        env={**os.environ, "PATH": path, "CODEX_HOME": str(home)},
        capture_output=True,
        check=False,
        timeout=30,
    )
    return done, home


def test_the_answer_is_the_last_agent_message_with_codexs_tokens() -> None:
    one_shot = ONE_SHOT.one_shot([SOL, LUNA])

    answer = one_shot.answer(lines(events("Release planning")).encode())

    assert answer.text == "Release planning"
    assert answer.usage == Usage(THREAD, "gpt-6-luna", 300, 0, 600, 7)
    assert answer.cost is None


def test_a_refused_turn_gives_codexs_reason_and_other_output_none() -> None:
    one_shot = ONE_SHOT.one_shot([SOL])

    with pytest.raises(ValueError, match=r"^Codex could not answer: unexpected status 401 Bad$"):
        one_shot.answer(lines(failed("unexpected status 401 Bad")).encode())
    with pytest.raises(ValueError, match=r"^Codex's answer could not be read$"):
        one_shot.answer(b'{"type": "turn.completed", "usage": {}}\nnot json\n')


@pytest.mark.parametrize(
    ("models", "named"),
    [
        pytest.param([SOL, LUNA, MINI], ("gpt-6-luna", "medium"), id="first-small"),
        pytest.param([SOL, MINI], ("gpt-5.1-codex-mini", ""), id="small-without-efforts"),
        pytest.param([SOL], ("gpt-6.2-sol", "low"), id="none-small"),
        pytest.param([], ("", ""), id="codexs-own"),
    ],
)
def test_the_smallest_listed_model_is_asked_at_its_lowest_effort(
    models: list[Model], named: tuple[str, str]
) -> None:
    one_shot = ONE_SHOT.one_shot(models)

    assert tuple(one_shot.command[:3]) == ("python3", "-I", "-c")
    assert tuple(one_shot.command[4:]) == named
    declared = codex(models).capabilities.one_shot
    assert declared is not None
    assert declared.command == one_shot.command


def test_the_asker_runs_codex_exec_read_only_with_nothing_kept(tmp_path: Path) -> None:
    done, home = asked(tmp_path, "gpt-6-luna", "medium")

    assert done.returncode == 0, done.stderr
    assert ONE_SHOT.one_shot([LUNA]).answer(done.stdout).text == "Release planning"
    noted = json.loads((home / "fixture-question-asked").read_text())
    arguments = noted["arguments"]
    assert arguments[:2] == ["exec", "--json"]
    kept_out = ("--ephemeral", "--skip-git-repo-check", "--ignore-user-config", "--ignore-rules")
    assert set(kept_out) <= set(arguments)
    assert arguments[arguments.index("--sandbox") + 1] == "read-only"
    settings = [arguments[i + 1] for i, word in enumerate(arguments) if word == "-c"]
    assert {"features.shell_tool=false", "features.hooks=false", 'web_search="disabled"'} <= set(
        settings
    )
    assert 'developer_instructions="Name it.\\nIn „three” words."' in settings
    assert 'model_reasoning_effort="medium"' in settings
    assert arguments[arguments.index("--model") + 1] == "gpt-6-luna"
    assert arguments[-1] == "-"
    assert noted["question"] == "What is the session about?"
    assert noted["folder"] == str(tmp_path / "asked")


def test_the_asker_leaves_codex_its_own_model_and_passes_a_refusal_on(tmp_path: Path) -> None:
    (tmp_path / "codex-home").mkdir()
    (tmp_path / "codex-home" / "fixture-answer-fails").touch()
    done, home = asked(tmp_path, "", "")

    arguments = json.loads((home / "fixture-question-asked").read_text())["arguments"]
    assert "--model" not in arguments
    assert not [word for word in arguments if word.startswith("model_reasoning_effort")]
    assert done.returncode == 0
    with pytest.raises(ValueError, match="unexpected status 401 Unauthorized"):
        ONE_SHOT.one_shot([]).answer(done.stdout)
