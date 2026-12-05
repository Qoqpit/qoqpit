"""Give shipped launchers their checkout filenames in the local integration tests."""

import os
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

PLUGINS = Path(__file__).resolve().parents[1] / "src" / "qoqpit" / "plugins"
FINDER = PLUGINS / "codex" / "find.py"
COPIES = {
    "hook.py": PLUGINS / "claude-code" / "hook.py",
    "launch.py": PLUGINS / "copilot" / "launch.py",
}


def run_finder(source: str, arguments: list[str]) -> bool:
    code = source.encode("utf-8")
    if code != FINDER.read_bytes():
        return False
    sys.argv = ["-c", *arguments]
    exec(compile(code, str(FINDER), "exec"), {"__name__": "__main__"})  # noqa: S102 - the test runs the shipped finder in its child process
    return True


def link_copy(path: Path) -> None:
    original = COPIES.get(path.name)
    if original is None or not path.is_absolute() or path.parent.parent.name != "launches":
        return
    assert path.read_bytes() == original.read_bytes()
    if path.resolve() == original:
        return
    # Keep the launch path for __file__ and argv[0]. Coverage resolves the link to the checkout.
    with TemporaryDirectory(dir=path.parent) as folder:
        link = Path(folder) / path.name
        link.symlink_to(original)
        link.replace(path)


def main() -> None:
    arguments = sys.argv[1:]
    if len(arguments) >= 2 and arguments[0] == "-I":
        entry, *rest = arguments[1:]
        if entry == "-c":
            if rest and run_finder(rest[0], rest[1:]):
                return
        else:
            link_copy(Path(entry))
    os.execv(sys.executable, [sys.executable, *arguments])  # noqa: S606 - pass other commands to the test interpreter


if __name__ == "__main__":
    main()
