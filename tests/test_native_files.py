"""The native-history command's boundaries on an isolated place."""

import base64
import json
from collections.abc import Callable
from pathlib import Path
from uuid import uuid4

import pytest

from qoqpit.remote import native_files

PRIMARY = "sessions/*/{id}.jsonl"
AUXILIARY = ["sessions/*/{id}-*.yml"]
type NativePlace = tuple[Path, str, Callable[[str, str], int]]


@pytest.fixture
def native_place(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> NativePlace:
    root = tmp_path / "native"
    conversation = str(uuid4())
    monkeypatch.setenv("QOQPIT_TEST_NATIVE_HOME", str(root))

    def run(mode: str, argument: str) -> int:
        return native_files.main(
            [
                mode,
                conversation,
                "QOQPIT_TEST_NATIVE_HOME",
                ".unused",
                PRIMARY,
                json.dumps(AUXILIARY),
                argument,
            ]
        )

    return root, conversation, run


def test_native_read_keeps_completed_entries_and_only_its_own_files(
    native_place: NativePlace, capsys: pytest.CaptureFixture[str]
) -> None:
    root, conversation, run = native_place
    folder = root / "sessions" / "kept"
    folder.mkdir(parents=True)
    primary = f"sessions/kept/{conversation}.jsonl"
    auxiliary = f"sessions/kept/{conversation}-state.yml"
    (root / primary).write_bytes(b'{"text":"kept"}\n{"text":"unfinished')
    (root / auxiliary).write_bytes(b"context: kept\n")
    (folder / f"{uuid4()}.jsonl").write_bytes(b'{"text":"another conversation"}\n')

    assert run("read", "1024") == 0
    output = capsys.readouterr()
    assert output.err == ""
    assert {name: base64.b64decode(value) for name, value in json.loads(output.out).items()} == {
        primary: b'{"text":"kept"}\n',
        auxiliary: b"context: kept\n",
    }


def test_native_read_refuses_ambiguous_or_oversized_history(
    native_place: NativePlace, capsys: pytest.CaptureFixture[str]
) -> None:
    root, conversation, run = native_place
    primary = root / "sessions" / "first" / f"{conversation}.jsonl"
    primary.parent.mkdir(parents=True)
    primary.write_bytes(b"{}\n")
    assert run("read", "2") == 2
    assert "over the copy size limit" in capsys.readouterr().err

    second = root / "sessions" / "second" / primary.name
    second.parent.mkdir()
    second.write_bytes(b"{}\n")
    assert run("read", "1024") == 2
    assert "More than one native file" in capsys.readouterr().err


def test_native_read_refuses_a_symbolic_link_to_unrelated_history(
    tmp_path: Path,
    native_place: NativePlace,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root, conversation, run = native_place
    other = tmp_path / "other.jsonl"
    other.write_bytes(b'{"text":"other conversation"}\n')
    link = root / "sessions" / "linked" / f"{conversation}.jsonl"
    link.parent.mkdir(parents=True)
    link.symlink_to(other)

    assert run("read", "1024") == 2
    output = capsys.readouterr()
    assert "must not follow symbolic links" in output.err
    assert not output.out


def test_native_install_refuses_unrelated_or_conflicting_files(
    tmp_path: Path,
    native_place: NativePlace,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root, conversation, run = native_place
    package = tmp_path / "history.json"
    primary = f"sessions/kept/{conversation}.jsonl"
    auxiliary = f"sessions/kept/{conversation}-state.yml"
    contents = {primary: b"{}\n", auxiliary: b"new\n"}
    encoded = {name: base64.b64encode(value).decode() for name, value in contents.items()}
    package.write_text(json.dumps({**encoded, "unrelated.jsonl": encoded[primary]}))

    assert run("install", str(package)) == 2
    assert "outside the native conversation" in capsys.readouterr().err
    assert not root.exists()

    package.write_text(json.dumps(encoded))
    existing = root / auxiliary
    existing.parent.mkdir(parents=True)
    existing.write_bytes(b"earlier\n")
    assert run("install", str(package)) == 2
    assert "Existing native data differs" in capsys.readouterr().err
    assert existing.read_bytes() == b"earlier\n"
    assert not (root / primary).exists()


def test_native_install_reuses_existing_files_but_refuses_an_empty_primary(
    tmp_path: Path, native_place: NativePlace, capsys: pytest.CaptureFixture[str]
) -> None:
    root, conversation, run = native_place
    primary = root / "sessions" / "kept" / f"{conversation}.jsonl"
    auxiliary = primary.with_name(f"{conversation}-state.yml")
    primary.parent.mkdir(parents=True)
    auxiliary.write_bytes(b"context: kept\n")
    files = {
        path.relative_to(root).as_posix(): base64.b64encode(content).decode()
        for path, content in ((primary, b"{}\n"), (auxiliary, auxiliary.read_bytes()))
    }
    package = tmp_path / "history.json"
    package.write_text(json.dumps(files))
    inode = auxiliary.stat().st_ino

    assert run("install", str(package)) == 0
    assert primary.read_bytes() == b"{}\n"
    assert auxiliary.stat().st_ino == inode

    package.unlink()
    assert run("install", str(package)) == 0
    assert primary.read_bytes() == b"{}\n"

    primary.write_bytes(b"")
    assert run("install", str(package)) == 2
    assert "native conversation file is empty" in capsys.readouterr().err

    second = root / "sessions" / "other" / primary.name
    second.parent.mkdir()
    second.write_bytes(b"{}\n")
    assert run("install", str(package)) == 2
    assert "More than one native file" in capsys.readouterr().err


def test_native_read_ignores_a_log_with_no_complete_entry(
    native_place: NativePlace, capsys: pytest.CaptureFixture[str]
) -> None:
    root, conversation, run = native_place
    primary = root / "sessions" / "kept" / f"{conversation}.jsonl"
    primary.parent.mkdir(parents=True)
    primary.write_bytes(b'{"text":"unfinished')
    assert run("read", "1024") == 0
    assert json.loads(capsys.readouterr().out) == {}


def test_native_install_refuses_missing_primary_and_paths_outside_the_layout(
    tmp_path: Path, native_place: NativePlace, capsys: pytest.CaptureFixture[str]
) -> None:
    root, conversation, run = native_place
    package = tmp_path / "history.json"
    entry = base64.b64encode(b"{}\n").decode()
    package.write_text(json.dumps({f"sessions/kept/{conversation}-state.yml": entry}))
    assert run("install", str(package)) == 2
    assert "native conversation history is missing" in capsys.readouterr().err

    package.write_text(json.dumps({f"sessions/../{conversation}.jsonl": entry}))
    assert run("install", str(package)) == 2
    assert "invalid path" in capsys.readouterr().err
    assert not (root / f"{conversation}.jsonl").exists()


def test_native_install_can_retry_after_the_package_disappears(
    tmp_path: Path, native_place: NativePlace, capsys: pytest.CaptureFixture[str]
) -> None:
    root, conversation, run = native_place
    folder = root / "sessions" / "kept"
    folder.mkdir(parents=True)
    primary = folder / f"{conversation}.jsonl"
    auxiliary = folder / f"{conversation}-state.yml"
    auxiliary.write_bytes(b"context: kept\n")
    package = tmp_path / "missing-package.json"

    assert run("read", "1024") == 0
    assert json.loads(capsys.readouterr().out) == {}
    assert run("install", str(package)) == 2
    assert "native conversation files could not be opened" in capsys.readouterr().err
    assert auxiliary.read_bytes() == b"context: kept\n"
    assert not primary.exists()

    package.write_text(
        json.dumps({primary.relative_to(root).as_posix(): base64.b64encode(b"{}\n").decode()})
    )
    assert run("install", str(package)) == 0
    assert primary.read_bytes() == b"{}\n"
    assert auxiliary.read_bytes() == b"context: kept\n"
