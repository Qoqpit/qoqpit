import os
import shlex
import subprocess
import sys
from pathlib import Path
from shutil import copy2

import pytest

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = (
    "value = 0\n" * 232 + "def run(flag):\n"
    "    if flag:\n"
    "        value = 1\n"
    "    return 0\n"
    "def unused():\n" + "    value = 0\n" * 9 + "def bonus():\n"
    "    return 0\n"
)
MEASURE = """\
import runpy
import sys

sample = runpy.run_path("src/qoqpit/plugins/sample/plugin.py")
sample["run"](True)
if sys.argv[1] != "below":
    sample["run"](False)
if sys.argv[1] == "above":
    sample["bonus"]()
"""
UV = """\
#!/bin/sh
set -eu
unset COVERAGE_PROCESS_CONFIG
test "$1" = run && test "$2" = --locked
shift 2
case "$*" in
    'coverage run -m pytest') exec {python} -m coverage run measure.py "$LEVEL" ;;
    'coverage '*) exec {python} -m "$@" ;;
    'python scripts/check_coverage.py') exec {python} scripts/check_coverage.py ;;
    'ruff '*|mypy*|lint-imports|'deptry .') exit 0 ;;
    'python scripts/rules.py'|'playwright install --only-shell chromium') exit 0 ;;
    *) exit 99 ;;
esac
"""


def run(folder: Path, env: dict[str, str], *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        args, check=False, cwd=folder, env=env, text=True, capture_output=True, timeout=30
    )


def setup(folder: Path, level: str) -> dict[str, str]:
    home = folder / "home"
    home.mkdir()
    binaries = folder / "bin"
    binaries.mkdir()
    uv = binaries / "uv"
    uv.write_text(UV.format(python=shlex.quote(sys.executable)))
    uv.chmod(0o700)
    sample = folder / "src/qoqpit/plugins/sample"
    sample.mkdir(parents=True)
    (sample / "plugin.py").write_text(SAMPLE)
    (folder / "measure.py").write_text(MEASURE)
    files = ("pyproject.toml", "scripts/check", "scripts/check_coverage.py", ".githooks/pre-push")
    for file in files:
        source = ROOT / file
        if source.exists():
            target = folder / file
            target.parent.mkdir(exist_ok=True)
            copy2(source, target)
    (folder / ".gitignore").write_text(".coverage*\n__pycache__/\nhome/\n")
    return {
        "HOME": str(home),
        "GIT_CONFIG_NOSYSTEM": "1",
        "LANG": "C.UTF-8",
        "PATH": f"{binaries}{os.pathsep}{os.defpath}",
        "LEVEL": level,
    }


@pytest.mark.parametrize(
    ("level", "expected", "counts"),
    [
        ("below", 2, "239/250 (statements 238/248, branches 1/2)"),
        ("at", 0, "240/250 (statements 238/248, branches 2/2)"),
        ("above", 0, "241/250 (statements 239/248, branches 2/2)"),
    ],
)
def test_check_and_pre_push_use_exact_coverage(
    tmp_path: Path, level: str, expected: int, counts: str
) -> None:
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    env = setup(checkout, level)
    check = run(checkout, env, "scripts/check")
    remote = tmp_path / "remote.git"
    for command in (
        ("init", "--bare", "--template=", str(remote)),
        ("init", "--template=", "-b", "main"),
        ("config", "core.hooksPath", ".githooks"),
        ("config", "user.name", "Coverage"),
        ("config", "user.email", "coverage@example.invalid"),
        ("add", "."),
        ("commit", "-m", "Sample"),
    ):
        git = run(checkout, env, "git", *command)
        assert git.returncode == 0, git.stderr
    push = run(checkout, env, "git", "push", str(remote), "HEAD:refs/heads/sample")
    branch = run(
        checkout, env, "git", "--git-dir", str(remote), "rev-parse", "--verify", "refs/heads/sample"
    )

    assert check.returncode == expected, check.stdout + check.stderr
    assert counts in check.stdout
    assert "src/qoqpit/plugins/sample/plugin.py" in check.stdout
    assert counts in push.stdout
    assert (push.returncode == 0) is (expected == 0), push.stderr
    assert (branch.returncode == 0) is (expected == 0)
