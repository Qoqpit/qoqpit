"""Give the shipped worker its checkout filename for coverage in the loopback test."""

import builtins
import os
import sys
from pathlib import Path
from types import CodeType

from coverage import Coverage

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "src/qoqpit/remote/ssh_place.py"


def worker_code(source: bytes, filename: str, mode: str) -> CodeType:
    assert filename == "ssh_place.py"
    assert source == SOURCE.read_bytes()
    return builtins.compile(source, str(SOURCE), mode)


def main() -> None:
    if "-c" not in sys.argv or "ssh_place.py" not in sys.argv[sys.argv.index("-c") + 1]:
        os.execv(sys.executable, [sys.executable, *sys.argv[1:]])  # noqa: S606 - pass through the synthetic program
    index = sys.argv.index("-c")
    command, sys.argv = sys.argv[index + 1], sys.argv[index + 1 :]
    measured = Coverage(
        config_file=str(ROOT / "pyproject.toml"),
        data_file=str(ROOT / ".coverage"),
        data_suffix=True,
        source=[str(SOURCE.parent)],
    )
    with measured.collect():
        exec(command, {"__name__": "__main__", "compile": worker_code})  # noqa: S102 - the test runs the isolated worker
    measured.save()


if __name__ == "__main__":
    main()
