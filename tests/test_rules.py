import subprocess
import sys
from pathlib import Path

import pytest

RULES = Path(__file__).parent.parent / "scripts" / "rules.py"

SETTINGS = """
[tool.qoqpit.checks]
max-module-lines = {limit}
remote = "src/qoqpit/remote"
plugins = "src/qoqpit/plugins"
plugin-api = "qoqpit.plugin_api"
"""


def check(root: Path, files: dict[str, str], limit: int = 5) -> tuple[int, str]:
    (root / "pyproject.toml").write_text(SETTINGS.format(limit=limit))
    (root / "src/qoqpit/remote").mkdir(parents=True)
    (root / "src/qoqpit/remote/__init__.py").write_text("")
    (root / "src/qoqpit/plugins").mkdir()
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text)
    done = subprocess.run(
        [sys.executable, str(RULES), str(root)], capture_output=True, text=True, check=False
    )
    return done.returncode, done.stdout


def test_a_tree_that_keeps_the_rules_passes(tmp_path: Path) -> None:
    files = {
        "src/qoqpit/a.py": 'import os  # noqa: F401 - kept for others\nx = "# noqa"\n',
        "tests/b.py": "y: int = 1  # type: ignore[assignment]  # the stub is wrong\n",
        "src/qoqpit/remote/run.py": "import json\nfrom . import tools\nfrom .tools import go\n",
        "src/qoqpit/remote/tools.py": "import qoqpit.remote\n",
        "src/qoqpit/plugins/my-plugin/plugin.py": (
            "import json\nimport anyio\nfrom qoqpit.plugin_api import Plugin\n"
            "from . import helpers\nfrom .helpers import go\n"
        ),
    }
    assert check(tmp_path, files) == (0, "")


def test_a_module_over_the_ceiling_fails(tmp_path: Path) -> None:
    code, output = check(tmp_path, {"src/qoqpit/page/app.js": "x;\n" * 6})
    assert code == 1
    assert output == "src/qoqpit/page/app.js: 6 lines, more than the 5 a module may have\n"


@pytest.mark.parametrize(
    ("comment", "problem"),
    [
        ("# noqa", "a noqa without a rule code"),
        ("# ruff: noqa", "a noqa without a rule code"),
        ("# noqa: F401", "a suppression without a reason after it"),
        ("# noqa: F401 -", "a suppression without a reason after it"),
        ("# type: ignore", "a type: ignore without an error code"),
        ("# type: ignore[attr-defined]", "a suppression without a reason after it"),
        ("# pragma: no cover", "a suppression without a reason after it"),
    ],
)
def test_a_suppression_names_its_rule_and_gives_a_reason(
    tmp_path: Path, comment: str, problem: str
) -> None:
    code, output = check(tmp_path, {"src/qoqpit/a.py": f"import os\nimport re  {comment}\n"})
    assert code == 1
    assert output == f"src/qoqpit/a.py:2: {problem}: {comment}\n"


@pytest.mark.parametrize(
    ("line", "name"),
    [
        ("import pydantic", "pydantic"),
        ("from starlette.requests import Request", "starlette.requests"),
        ("from .. import kernel", "qoqpit"),
        ("from ..kernel import core", "qoqpit.kernel"),
        ("import qoqpit.kernel.core", "qoqpit.kernel.core"),
    ],
)
def test_code_for_another_machine_imports_the_standard_library_only(
    tmp_path: Path, line: str, name: str
) -> None:
    code, output = check(tmp_path, {"src/qoqpit/remote/run.py": f"import json\n{line}\n"})
    assert code == 1
    assert output == (
        f"src/qoqpit/remote/run.py:2: imports {name}, "
        "but code for another machine imports the standard library only\n"
    )


@pytest.mark.parametrize(
    ("line", "name"),
    [
        ("from qoqpit.kernel.plugins import Plugin", "qoqpit.kernel.plugins"),
        ("import qoqpit.kernel.api.table", "qoqpit.kernel.api.table"),
        ("from qoqpit.page import app", "qoqpit.page"),
        ("from qoqpit import plugin_api_extra", "qoqpit"),
        ("from ...kernel import core", "qoqpit.kernel"),
        ("from .. import other_plugin", "qoqpit.plugins"),
        ("import qoqpit.plugins.other_plugin", "qoqpit.plugins.other_plugin"),
    ],
)
def test_a_plugin_imports_nothing_of_qoqpit_but_the_plugin_api(
    tmp_path: Path, line: str, name: str
) -> None:
    files = {"src/qoqpit/plugins/my-plugin/plugin.py": f"import json\n{line}\n"}
    code, output = check(tmp_path, files)
    assert code == 1
    assert output == (
        f"src/qoqpit/plugins/my-plugin/plugin.py:2: imports {name}, "
        "but a plugin imports nothing of qoqpit but qoqpit.plugin_api\n"
    )


def test_the_built_in_plugins_and_the_guide_s_example_keep_the_rules(tmp_path: Path) -> None:
    repository = RULES.parent.parent
    guide = (repository / "docs/plugins.md").read_text()
    example = guide.split("```python standup/plugin.py\n")[1].split("```")[0]
    files = {
        f"src/qoqpit/plugins/{path.relative_to(repository / 'src/qoqpit/plugins')}": (
            path.read_text()
        )
        for path in (repository / "src/qoqpit/plugins").rglob("*")
        if path.is_file() and "__pycache__" not in path.parts
    }
    files["src/qoqpit/plugins/standup/plugin.py"] = example
    assert "from qoqpit.plugin_api import" in example
    assert check(tmp_path, files, limit=500) == (0, "")
