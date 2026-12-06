"""Running copies stay usable when a synthetic harness has unsafe native files."""

import json
from pathlib import Path

import anyio
import pytest

from tests.copy_support import BACKUP, git, repository
from tests.native_memory import KEPT, REMEMBER, remembered
from tests.test_native_backup import (
    NativeRun,
    _ask,
    _call,
    _native_file,
    _real_recall,
    _save,
    _serve,
)


@pytest.mark.usefixtures("measure_plugin_launchers")
def test_native_copy_recovers_when_its_unsafe_file_is_repaired(tmp_path: Path) -> None:
    remote = anyio.run(repository, tmp_path)
    harness = "claude-code"
    work = tmp_path / "work"
    work.mkdir()
    run = NativeRun(harness=harness, folder=work)
    with _serve(tmp_path / "before", run=run) as source:
        session = _call(source, "sessions.create", place="local", folder=str(work), harness=harness)
        _ask(source, session["id"], REMEMBER, KEPT)
        session = _call(source, "sessions.get", id=session["id"])
        native = _native_file(source.home, harness, session["conversation"])
        relative = native.relative_to(source.home)
        original = native.read_bytes()
        marker = remembered(native)
        other = tmp_path / "unrelated.jsonl"
        other.write_bytes(b'{"text":"not owned by the session"}\n')
        native.unlink()
        native.symlink_to(other)

        _save(source, remote, [])
        before = anyio.run(git, remote, "rev-parse", BACKUP).stdout
        manifest = anyio.run(git, remote, "show", f"{BACKUP}:copy.json").stdout
        assert json.loads(manifest)["omitted"] == [f"native-history/{session['id']}.json"]
        tree = anyio.run(git, remote, "ls-tree", "-r", BACKUP).stdout
        assert b"data/settings.json" in tree
        assert b"native-history" not in tree

        native.unlink()
        native.write_bytes(original)
        _call(source, "settings.set", key="kernel.theme", value="dark")
        _save(source, remote, [session["id"]])
        assert anyio.run(git, remote, "rev-parse", f"{BACKUP}^").stdout == before
        manifest = anyio.run(git, remote, "show", f"{BACKUP}:copy.json").stdout
        assert json.loads(manifest)["omitted"] == []

    with _serve(tmp_path / "after", remote, run=run) as restored:
        native = restored.home / relative
        native.parent.mkdir(parents=True, exist_ok=True)
        native.touch()
        refused = restored.call("kernel.sessions.resume", {"id": session["id"]})
        assert "could not be installed" in json.dumps(refused["error"])
        assert native.read_bytes() == b""

        native.unlink()
        _real_recall(restored, harness, restored.home, (session, marker, original))
