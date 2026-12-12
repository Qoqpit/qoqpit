import os
from pathlib import Path

import pytest

from qoqpit.kernel.restart import code_version
from qoqpit.kernel.server import restart_command


def test_only_what_a_restart_loads_asks_for_one(tmp_path: Path) -> None:
    (tmp_path / "page").mkdir()
    (tmp_path / "app.py").write_text("one")
    first = code_version(tmp_path)
    (tmp_path / "page" / "app.js").write_text("two")
    assert code_version(tmp_path) == first
    os.utime(tmp_path / "app.py", ns=(1, 1))
    assert code_version(tmp_path) != first


@pytest.mark.parametrize("restore", [["--restore-from", "repo"], ["--restore-from=repo"]])
def test_a_restart_does_not_restore_again(restore: list[str]) -> None:
    assert restart_command(["qoqpit", "serve", *restore, "--port", "1"]) == [
        "qoqpit",
        "serve",
        "--port",
        "1",
    ]
