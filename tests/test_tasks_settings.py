"""The settings of Tasks: the repositories as rows, an earlier comma-separated value
rewritten as rows, and the default kind, place and harness chosen from what the kernel
lists."""

import json
from pathlib import Path

import pytest

from qoqpit.kernel.core import Kernel
from qoqpit.testing.fake_harness import FakeHarness
from tests.sessions import refusal
from tests.sessions import running as running_fake
from tests.test_session_worktrees import GitPlace
from tests.test_tasks import KIND, kind_file

pytestmark = pytest.mark.anyio


async def test_the_default_kind_place_and_harness_are_chosen_from_what_the_kernel_lists(
    tmp_path: Path,
) -> None:
    data = tmp_path / "data"
    kind_file(data)
    async with running_fake(data, FakeHarness(), GitPlace(tmp_path / "worktrees")) as kernel:
        listed = (await kernel.call("kernel.settings.list"))["settings"]
        offered = {s["key"]: s["offered"] for s in listed if s["key"].startswith("tasks.")}
        kinds = (await kernel.call("tasks.kinds"))["values"]
        places = (await kernel.call("tasks.places"))["values"]
        harnesses = (await kernel.call("tasks.harnesses"))["values"]
        enabled = (await kernel.call("kernel.harnesses.list"))["harnesses"]

    assert offered == {
        "tasks.enabled": None,
        "tasks.repositories": None,
        "tasks.agentKind": "tasks.kinds",
        "tasks.place": "tasks.places",
        "tasks.harness": "tasks.harnesses",
        "tasks.maxWorking": None,
    }
    assert {"value": KIND, "label": "Task worker"} in kinds
    assert {"value": "fake", "label": "Fake place"} in places
    assert harnesses == [
        {"value": "", "label": f"First enabled: {enabled[0]['name']}"},
        *({"value": h["id"], "label": h["name"]} for h in enabled),
    ]
    assert {"value": "fake", "label": "Fake"} in harnesses


async def test_the_repositories_are_rows_and_the_earlier_form_is_rewritten_as_rows() -> None:
    kernel = Kernel()
    await kernel.start()
    key = "tasks.repositories"
    await kernel.call("kernel.settings.set", {"key": key, "value": "Example/One=/work/one, a/b"})
    await kernel.call("kernel.plugins.disable", {"id": "tasks"})
    await kernel.call("kernel.plugins.enable", {"id": "tasks"})
    rewritten = (await kernel.call("kernel.settings.get", {"key": key}))["value"]
    listed = (await kernel.call("kernel.settings.list"))["settings"]
    form = next(setting["items"] for setting in listed if setting["key"] == key)
    bad_folder = await refusal(
        kernel, "kernel.settings.set", {"key": key, "value": '{"a/b": {"folder": 3}}'}
    )

    assert json.loads(rewritten) == {"example/one": {"folder": "/work/one"}, "a/b": {}}
    assert (form["shape"], [field["name"] for field in form["fields"]]) == (
        "keyed",
        ["repository", "folder"],
    )
    assert "folder is not a path" in bad_folder.data["reason"]
