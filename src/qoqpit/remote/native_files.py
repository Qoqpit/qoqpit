"""Read and install only the native files named by a conversation's layout, and remove a
copy of a conversation that its harness made, with the folders that hold only it."""

import base64
import json
import os
import shutil
import stat
import sys
import tempfile
from fnmatch import fnmatchcase
from pathlib import Path, PurePosixPath
from uuid import UUID


class HistoryError(Exception):
    pass


def matches(name: str, pattern: str) -> bool:
    parts = PurePosixPath(name).parts
    rule = PurePosixPath(pattern).parts
    return len(parts) == len(rule) and all(
        fnmatchcase(part, glob) for part, glob in zip(parts, rule, strict=True)
    )


def checked(root: Path, name: str) -> Path:
    path = PurePosixPath(name)
    if (
        path.is_absolute()
        or path.as_posix() != name
        or any(part.startswith(".") for part in path.parts)
    ):
        raise HistoryError("The native history contains an invalid path.")
    target = root / path
    if target.resolve() != target:
        raise HistoryError("The native history must not follow symbolic links.")
    return target


def own_files(root: Path, patterns: list[str]) -> list[str]:
    paths = set()
    for pattern in patterns:
        for path in root.glob(pattern):
            name = path.relative_to(root).as_posix()
            _ = checked(root, name)
            if stat.S_ISREG(path.lstat().st_mode):
                paths.add(name)
    return sorted(paths)


def read_history(root: Path, required: str, extra: list[str], limit: int) -> dict[str, str]:
    primary = own_files(root, [required])
    if len(primary) > 1:
        raise HistoryError("More than one native file matches this conversation.")
    if not primary:
        return {}
    files = {}
    for name in [*primary, *own_files(root, extra)]:
        with checked(root, name).open("rb") as file:
            content = file.read(limit + 1)
        if len(content) > limit:
            raise HistoryError("The native history is over the copy size limit.")
        if name.endswith(".jsonl") and not content.endswith(b"\n"):
            content = content[: content.rfind(b"\n") + 1]
        if name == primary[0] and not content:
            return {}
        limit -= len(content)
        files[name] = base64.b64encode(content).decode("ascii")
    return files


def install_file(target: Path, content: bytes) -> None:
    target.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=target.parent, prefix=".qoqpit-history-") as temporary:
        temporary.write(content)
        temporary.flush()
        os.fsync(temporary.fileno())
        target.hardlink_to(temporary.name)


def install_history(root: Path, required: str, extra: list[str], package: Path) -> None:
    existing = own_files(root, [required])
    if len(existing) > 1:
        raise HistoryError("More than one native file matches this conversation.")
    if existing:
        if (root / existing[0]).stat().st_size == 0:
            raise HistoryError("The native conversation file is empty.")
        return
    contents = json.loads(package.read_bytes())
    primary = [name for name in contents if matches(name, required)]
    if len(primary) != 1:
        raise HistoryError("The native conversation history is missing.")
    files = {}
    for name, value in contents.items():
        if name != primary[0] and not any(matches(name, pattern) for pattern in extra):
            raise HistoryError("The copy contains data from outside the native conversation.")
        files[checked(root, name)] = base64.b64decode(value, validate=True)
    latest = root / primary[0]
    for target in [*(path for path in files if path != latest), latest]:
        content = files[target]
        if not target.exists(follow_symlinks=False):
            install_file(target, content)
        elif target.read_bytes() != content:
            raise HistoryError("Existing native data differs from this conversation's copy.")


def remove_copy(root: Path, required: str, extra: list[str], folders: list[str]) -> None:
    """Remove the copy's files of the layout, then each folder that holds only the copy."""
    for name in own_files(root, [required, *extra]):
        checked(root, name).unlink(missing_ok=True)
    for pattern in folders:
        for path in root.glob(pattern):
            if path.is_symlink() or path.resolve() != path or root not in path.parents:
                raise HistoryError("The copy's folder must not follow symbolic links.")
            if path.is_dir():
                shutil.rmtree(path)


def main(argv: list[str]) -> int:
    mode, conversation, environment, fallback, pattern, auxiliary, argument, *private = argv
    try:
        validate_id(conversation)
        home = next(iter(private), "")
        directory = (
            Path(home) / fallback if home else os.environ.get(environment) or Path.home() / fallback
        )
        root = Path(directory).expanduser().resolve()
        required = pattern.replace("{id}", conversation)
        extras = [rule.replace("{id}", conversation) for rule in json.loads(auxiliary)]
        if mode == "read":
            sys.stdout.write(json.dumps(read_history(root, required, extras, int(argument))) + "\n")
        elif mode == "remove":
            folders = [rule.replace("{id}", conversation) for rule in json.loads(argument)]
            remove_copy(root, required, extras, folders)
        else:
            install_history(root, required, extras, Path(argument))
    except HistoryError as error:
        sys.stderr.write(f"{error}\n")
        return 2
    except (OSError, ValueError, TypeError):
        sys.stderr.write("The native conversation files could not be opened.\n")
        return 2
    return 0


def validate_id(conversation: str) -> None:
    if str(UUID(conversation)) != conversation:
        raise HistoryError("The native conversation identifier is invalid.")


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
