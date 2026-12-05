"""Find the running Codex rollout and check the boundary of a resumed one."""

import json
from pathlib import Path
from uuid import uuid4

import pytest

from tests.codex import FIND


def test_finder_requires_positive_metadata_and_a_writer_in_the_pane(tmp_path: Path) -> None:
    def process(pid: str, name: str = "codex") -> Path:
        proc = tmp_path / pid
        (proc / "fd").mkdir(parents=True)
        (proc / "fdinfo").mkdir()
        (proc / "comm").write_text(name + "\n")
        return proc

    def opened(
        proc: Path, number: int, date: str = "04", mode: str = "2", **change: object
    ) -> Path:
        thread = str(uuid4())
        path = tmp_path / f"rollout-2026-12-{date}T00-00-00-{thread}.jsonl"
        meta = {
            "id": thread,
            "source": "cli",
            "originator": "codex-tui",
            "timestamp": f"2026-12-{date}T00:00:00Z",
        } | change
        path.write_text(json.dumps({"type": "session_meta", "payload": meta}) + "\n")
        (proc / "fd" / str(number)).symlink_to(path)
        (proc / "fdinfo" / str(number)).write_text(f"flags:\t{mode}\n")
        return path

    pane, other_pane, unrelated = process("100"), process("200"), process("300", "sh")
    first = opened(pane, 1)
    other = opened(other_pane, 1, "08")
    opened(unrelated, 1, "10")
    opened(pane, 2, "09", "0")
    opened(pane, 3, "09", source={"subagent": "worker"})
    opened(pane, 4, "09", id="wrong")
    opened(pane, 5, "09").write_text(json.dumps({"payload": {"source": "cli"}}))
    opened(pane, 6, "09").write_text("not json\n")

    assert FIND.find(pane) == first
    assert FIND.find(other_pane) == other
    assert FIND.find(unrelated) is None
    assert FIND.find(tmp_path / "missing") is None
    second = opened(pane, 7, "05")
    first.touch()
    assert FIND.find(pane) == second
    opened(pane, 8, "05")
    assert FIND.find(pane) is None


def test_resume_position_locates_only_the_named_file_without_following_it(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    process, root = tmp_path / "process", tmp_path / "codex-home"
    (process / "fd").mkdir(parents=True)
    (process / "comm").write_text("codex\n")
    (process / "environ").write_bytes(f"HOME=/wrong\0CODEX_HOME={root}\0OTHER=synthetic\0".encode())
    thread = str(uuid4())
    folder = root / "sessions/2026/12/05"
    folder.mkdir(parents=True)
    file = folder / f"rollout-2026-12-05T00-00-00-{thread}.jsonl"
    metadata = {
        "type": "session_meta",
        "payload": {
            "id": thread,
            "source": "cli",
            "originator": "codex-tui",
            "timestamp": "2026-12-05T00:00:00Z",
        },
    }
    file.write_text(json.dumps(metadata) + "\n")
    info = file.stat()
    FIND.input_source(process, None)
    assert capsys.readouterr().out == "null\n"
    FIND.input_source(process, thread)
    assert json.loads(capsys.readouterr().out) == [
        str(file),
        info.st_dev,
        info.st_ino,
        info.st_size,
        False,
    ]
    assert FIND.find(process) is None
    with pytest.raises(SystemExit, match="could not be identified"):
        FIND.input_source(process, str(uuid4()))
    duplicate = folder / f"rollout-later-{thread}.jsonl"
    duplicate.write_bytes(file.read_bytes())
    with pytest.raises(SystemExit, match="could not be identified"):
        FIND.input_source(process, thread)


def test_a_replaced_resume_file_is_refused_during_discovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path, replacement = tmp_path / "rollout.jsonl", tmp_path / "replacement.jsonl"
    path.write_text("before")
    replacement.write_text("after")

    def replace(_path: Path) -> str:
        replacement.replace(path)
        return "a verified source"

    monkeypatch.setattr(FIND, "created", replace)
    with pytest.raises(SystemExit, match="changed during discovery"):
        FIND.report_position(tmp_path, path, opened=False)
