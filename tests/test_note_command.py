"""The agents' note command, run as a program against a kernel served in the test's process
with the fake harness, as the kernel installs it for a session beside the message command."""

import asyncio
import io
import json
import os
import re
import stat
import subprocess
import sys
from collections.abc import Iterator
from contextlib import redirect_stderr, redirect_stdout
from importlib.resources import files
from pathlib import Path
from typing import Any
from unittest import mock

import pytest

from qoqpit.kernel.core import Kernel
from qoqpit.kernel.message_envelopes import FOLDER_VARIABLE, IDENTITY
from qoqpit.kernel.message_records import message_launch
from qoqpit.kernel.notes import COMMAND
from qoqpit.remote import note_command as command
from qoqpit.testing.places import FakePlace
from tests.kernel import free_port
from tests.messages import answering, place
from tests.page import Served, served
from tests.sessions import create
from tests.test_message_command import losing_answers, shell
from tests.test_pages import FakePage

SOURCE = Path(str(files("qoqpit.remote").joinpath("note_command.py")))
PLAN = "<h1>Plan</h1><p>Read the code.</p>"


@pytest.fixture
def kernel(tmp_path: Path) -> Iterator[tuple[Served, FakePlace, dict[str, str]]]:
    """A served kernel with two sessions in the local place: Planner and Worker."""
    local, ids = place(), {}

    async def prepare(kernel: Kernel) -> None:
        ids["Planner"] = (
            await create(kernel, place="local", name="Planner", kind="helpful-assistant")
        )["id"]
        ids["Worker"] = (await create(kernel, place="local", name="Worker"))["id"]

    with served(tmp_path / "data", free_port(), answering(), prepare, local) as serving:
        yield serving, local, ids


def installed(local: FakePlace, id: str, folder: Path, **changes: Any) -> Path:
    """The session's command folder as the kernel installed it, copied to `folder`, with
    its identity changed by `changes`."""
    prefix = f"{local.LAUNCHES}/{message_launch(id)}"
    assert local.files[f"{prefix}/{COMMAND}"].data == SOURCE.read_bytes()
    assert local.modes[f"{prefix}/{COMMAND}"] == 0o700
    identity = {**json.loads(local.files[f"{prefix}/{IDENTITY}"].data), **changes}
    folder.mkdir(parents=True, exist_ok=True)
    (folder / IDENTITY).write_text(json.dumps(identity))
    script = folder / COMMAND
    script.write_bytes(local.files[f"{prefix}/{COMMAND}"].data)
    script.chmod(0o700)
    return folder


def program(
    folder: Path, *arguments: str, stdin: str = "", name: str = COMMAND
) -> subprocess.CompletedProcess[str]:
    """The installed command, run as a program from an agent's shell."""
    assert SOURCE.stat().st_mode & stat.S_IXUSR
    return subprocess.run(
        [str(folder / name), *arguments],
        input=stdin,
        env=shell(**{FOLDER_VARIABLE: str(folder)}),
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )


def run(folder: Path | None, *arguments: str, stdin: str = "") -> subprocess.CompletedProcess[str]:
    """The command run in the test's process, as the program would run, so that its
    coverage is measured."""
    out, err = io.StringIO(), io.StringIO()
    with (
        mock.patch.dict(os.environ, {FOLDER_VARIABLE: str(folder or "")}),
        mock.patch.object(sys, "stdin", io.StringIO(stdin)),
        redirect_stdout(out),
        redirect_stderr(err),
    ):
        try:
            code = command.main(list(arguments))
        except SystemExit as stopped:
            code = int(stopped.code or 0)
    return subprocess.CompletedProcess(arguments, code, out.getvalue(), err.getvalue())


def answer(folder: Path, *arguments: str, stdin: str = "") -> Any:
    done = run(folder, *arguments, stdin=stdin)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def test_a_fake_agent_creates_a_note_from_its_launch_instructions(
    kernel: tuple[Served, FakePlace, dict[str, str]], tmp_path: Path
) -> None:
    serving, local, ids = kernel
    environment = serving.harness.launches[ids["Planner"]].environment
    instructions = environment["FAKE_INSTRUCTIONS"]
    help_command = re.search(r'`"\$([A-Z_]+)/([a-z-]+)" --help`', instructions)
    assert help_command is not None
    variable, name = help_command.groups()
    assert f"{environment[variable]}/{name}" in local.files
    assert all(f"`{action}`" in instructions for action in ("list", "show", "create", "write"))
    assert all(rule in instructions for rule in ("safe HTML", "inline SVG", "`--base`"))
    folder = installed(local, ids["Planner"], tmp_path / "planner")

    help_text = program(folder, "--help", name=name)
    assert help_text.returncode == 0
    assert "create" in help_text.stdout
    create_help = program(folder, "create", "--help", name=name)
    assert create_help.returncode == 0
    assert "title" in create_help.stdout
    assert "standard input" in help_text.stdout
    created = program(folder, "create", "Synthetic plan", stdin=PLAN, name=name)
    assert created.returncode == 0, created.stderr

    listed = serving.call("kernel.notes.list", {"session": ids["Planner"]})["notes"]
    assert [(note["id"], note["writer"]) for note in listed] == [("synthetic-plan", ids["Planner"])]


def test_the_command_lists_shows_creates_and_writes_its_sessions_notes(
    kernel: tuple[Served, FakePlace, dict[str, str]], tmp_path: Path
) -> None:
    serving, local, ids = kernel
    planner = installed(local, ids["Planner"], tmp_path / "planner")
    worker = installed(local, ids["Worker"], tmp_path / "worker")

    created = json.loads(program(planner, "create", "Login plan", stdin=PLAN).stdout)
    shown = answer(planner, "show", "login-plan")
    (tmp_path / "next.html").write_text("<p>Second.</p>")
    written = answer(
        planner,
        "write",
        "login-plan",
        "--base",
        str(shown["version"]),
        "--file",
        str(tmp_path / "next.html"),
        "--title",
        "Login plan, step 2",
    )
    earlier = answer(planner, "show", "login-plan", "--version", "1")
    versions = answer(planner, "versions", "login-plan")
    other = answer(worker, "create", "Login plan", stdin="<p>Mine.</p>")

    assert (created["id"], created["version"], created["writer"]) == (
        "login-plan",
        1,
        ids["Planner"],
    )
    assert shown["content"] == PLAN
    assert (written["version"], written["title"], written["content"]) == (
        2,
        "Login plan, step 2",
        "<p>Second.</p>",
    )
    assert earlier["content"] == PLAN
    assert [v["version"] for v in versions] == [1, 2]
    assert other["id"] == "login-plan-2"
    assert [n["id"] for n in answer(planner, "list")] == ["login-plan"]
    assert [n["id"] for n in answer(worker, "list")] == ["login-plan-2"]
    assert serving.call("kernel.notes.get", {"id": "login-plan"})["writer"] == ids["Planner"]


def test_a_write_from_an_old_version_is_refused_with_the_reason_and_changes_nothing(
    kernel: tuple[Served, FakePlace, dict[str, str]], tmp_path: Path
) -> None:
    serving, local, ids = kernel
    planner = installed(local, ids["Planner"], tmp_path / "planner")
    answer(planner, "create", "Plan", stdin=PLAN)
    answer(planner, "write", "plan", "--base", "1", stdin="<p>Two.</p>")

    stale = program(planner, "write", "plan", "--base", "1", stdin="<p>Lost?</p>")
    script = run(planner, "write", "plan", "--base", "2", stdin="<script>x()</script>")
    worker = installed(local, ids["Worker"], tmp_path / "worker")
    foreign = run(worker, "write", "plan", "--base", "2", stdin="<p>Mine.</p>")
    missing = run(planner, "show", "nothing")

    assert stale.returncode == script.returncode == foreign.returncode == 1
    assert stale.stderr.startswith(
        "qoqpit-note: refused: the note plan was written again after version 1: it is at "
        'version 2, written by session "Planner" at '
    )
    assert script.stderr == "qoqpit-note: refused: a note may not hold the element <script>\n"
    assert 'is held by "Planner", not by this session' in foreign.stderr
    assert missing.stderr == "qoqpit-note: refused: Unknown note\n"
    note = serving.call("kernel.notes.get", {"id": "plan"})
    assert (note["version"], note["content"]) == (2, "<p>Two.</p>")


def test_a_write_or_create_whose_answer_was_lost_is_kept_once(
    kernel: tuple[Served, FakePlace, dict[str, str]], tmp_path: Path
) -> None:
    serving, local, ids = kernel
    with losing_answers(serving.port, 2) as port:
        flaky = installed(
            local, ids["Planner"], tmp_path / "f1", api=f"http://127.0.0.1:{port}/api/v1"
        )
        created = answer(flaky, "create", "Plan", stdin=PLAN)
    with losing_answers(serving.port, 1) as port:
        flaky = installed(
            local, ids["Planner"], tmp_path / "f2", api=f"http://127.0.0.1:{port}/api/v1"
        )
        written = answer(
            flaky, "write", "plan", "--base", "1", "--title", "Second", stdin="<p>Two.</p>"
        )

    assert (created["id"], created["version"]) == ("plan", 1)
    assert (written["version"], written["title"], written["content"]) == (
        2,
        "Second",
        "<p>Two.</p>",
    )
    assert [n["id"] for n in serving.call("kernel.notes.list")["notes"]] == ["plan"]
    assert len(serving.call("kernel.notes.versions", {"id": "plan"})["versions"]) == 2


def test_stale_writes_conflict_even_when_their_writer_and_content_match(
    kernel: tuple[Served, FakePlace, dict[str, str]], tmp_path: Path
) -> None:
    serving, local, ids = kernel
    planner = installed(local, ids["Planner"], tmp_path / "planner")
    answer(planner, "create", "Plan", stdin=PLAN)
    write = ("write", "plan", "--base", "1", "--title")
    written = answer(planner, *write, "First choice", stdin=PLAN)

    definitive = program(planner, *write, "First choice", stdin=PLAN)
    with losing_answers(serving.port, 1) as port:
        flaky = installed(
            local, ids["Planner"], tmp_path / "flaky", api=f"http://127.0.0.1:{port}/api/v1"
        )
        different_title = run(flaky, *write, "Other choice", stdin=PLAN)

    for rejected in (definitive, different_title):
        assert rejected.returncode == 1
        assert "written again after version 1" in rejected.stderr
    assert answer(planner, "show", "plan") == written


def test_the_command_can_create_a_note_with_the_title_of_a_deleted_one(
    kernel: tuple[Served, FakePlace, dict[str, str]], tmp_path: Path
) -> None:
    serving, local, ids = kernel
    planner = installed(local, ids["Planner"], tmp_path / "planner")
    first = answer(planner, "create", "Plan", stdin=PLAN)
    serving.call("kernel.notes.delete", {"id": first["id"]})
    second = answer(planner, "create", "Plan", stdin=PLAN)
    assert second["id"] == "plan-2"


def test_the_command_tells_why_it_did_nothing(
    kernel: tuple[Served, FakePlace, dict[str, str]], tmp_path: Path
) -> None:
    _serving, local, ids = kernel
    closed = installed(
        local, ids["Planner"], tmp_path / "closed", api=f"http://127.0.0.1:{free_port()}/api/v1"
    )
    planner = installed(local, ids["Planner"], tmp_path / "planner")

    gone = run(closed, "list")
    unread = run(planner, "create", "Plan", "--file", str(tmp_path / "none.html"))
    baseless = run(planner, "write", "plan", stdin=PLAN)
    unset = run(None, "list")

    assert gone.returncode == 3
    assert "the kernel did not answer" in gone.stderr
    assert unread.returncode == baseless.returncode == unset.returncode == 2
    assert "none.html" in unread.stderr
    assert "--base" in baseless.stderr
    assert f"${FOLDER_VARIABLE} is not set" in unset.stderr


def test_a_title_whose_ids_are_all_taken_is_refused(
    kernel: tuple[Served, FakePlace, dict[str, str]], tmp_path: Path
) -> None:
    serving, local, ids = kernel
    planner = installed(local, ids["Planner"], tmp_path / "planner")
    for number in range(1, command.TRIES + 1):
        id = "plan" if number == 1 else f"plan-{number}"
        serving.call("kernel.notes.create", {"title": "Plan", "content": PLAN, "id": id})

    full = run(planner, "create", "Plan", stdin=PLAN)
    race = mock.patch.object(command, "call", side_effect=_taken_meanwhile(command.call))
    with race:
        raced = run(planner, "create", "Fresh", stdin=PLAN)

    assert (full.returncode, full.stderr) == (
        1,
        "qoqpit-note: no free id for a note named 'Plan': give another title\n",
    )
    assert json.loads(raced.stdout)["id"] == "fresh-2"


def _taken_meanwhile(call: Any) -> Any:
    """The kernel's answers, with the first id tried for a note taken by another just
    before the command creates it."""
    raced = [False]

    def answer(api: str, method: str, params: dict[str, Any]) -> Any:
        if method == "kernel.notes.create" and not raced[0]:
            raced[0] = True
            call(api, method, {**params, "key": None, "content": "<p>Other.</p>"})
        return call(api, method, params)

    return answer


def test_the_command_opens_a_note_on_the_page_points_at_a_part_and_clears_the_frame(
    kernel: tuple[Served, FakePlace, dict[str, str]], tmp_path: Path
) -> None:
    serving, local, ids = kernel
    planner = installed(local, ids["Planner"], tmp_path / "planner")
    answer(planner, "create", "Release checklist", stdin=PLAN)
    usage = program(planner, "--help").stdout
    assert all(action in usage for action in ("open", "point", "clear"))
    told = serving.harness.launches[ids["Planner"]].environment["FAKE_INSTRUCTIONS"]
    assert all(f"`{action}`" in told for action in ("open <title>", "point <part>", "clear"))

    kept = answer(planner, "open", "release checklist")
    nowhere = run(planner, "point", "Export")
    assert (kept["pages"], kept["kept"]) == (0, True)
    assert (nowhere.returncode, nowhere.stderr) == (
        1,
        "qoqpit-note: refused: no page took it: no open page shows this session\n",
    )

    async def open_page() -> FakePage:
        assert serving.kernel is not None
        page = FakePage(serving.kernel, lambda move: (True, f"{move['op']} taken."))
        await page.show(ids["Planner"])
        return page

    page: FakePage = serving.run(open_page)
    assert serving.loop is not None
    answering_page = asyncio.run_coroutine_threadsafe(page.serve(), serving.loop)
    try:
        opened = answer(planner, "open", "release-checklist")
        pointed = answer(planner, "point", "Export", "--note", "Release checklist")
        cleared = answer(planner, "clear")
    finally:
        answering_page.cancel()

    assert (opened["pages"], opened["kept"]) == (1, False)
    assert (pointed, cleared) == (
        {"pages": 1, "said": "notePoint taken."},
        {"pages": 1, "said": "noteClear taken."},
    )
    # The note kept while no page was open came to the page first, once.
    shown = {"note": "release-checklist", "title": "Release checklist"}
    assert [(move["op"], move["args"], move["kept"]) for move in page.moves] == [
        ("note", shown, True),
        ("note", shown, False),
        ("notePoint", {"part": "Export", "note": "release-checklist"}, False),
        ("noteClear", {}, False),
    ]
