"""What marks a session in the page: the mark a harness plugin gives its harness, and the
icon a kind of agent names."""

import re
from pathlib import Path
from typing import Any

import pytest

import qoqpit.plugins
from qoqpit.kernel.core import Kernel
from tests.plugin_folders import manifest, write_plugin
from tests.test_agent_kinds import kinds, write

pytestmark = pytest.mark.anyio

BUILT_IN = ("claude-code", "codex", "copilot")
PLUGINS = Path(qoqpit.plugins.__file__).parent
SVG = "http://www.w3.org/2000/svg"
MARK = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><path d="M4 4h16v16z"/></svg>'


def marked_plugin(plugins: Path, folder: str, mark: str) -> None:
    write_plugin(
        plugins,
        folder,
        {
            "plugin.toml": manifest(folder, module='"plugin.py"', static='"static"')
            + "\n[contributes.harnesses]\n",
            "plugin.py": (
                "from qoqpit.plugin_api import HARNESSES, Plugin\n"
                "from qoqpit.testing.fake_harness import FakeHarness\n\n"
                "class Marked(FakeHarness):\n"
                f"    mark = {mark!r}\n\n"
                "def setup(plugin: Plugin) -> None:\n"
                f"    plugin.contribute(HARNESSES, Marked({folder!r}, 'Marked agent'))\n"
            ),
            "static/mark.svg": MARK,
            "static/notes.css": "",
        },
    )


async def harnesses(kernel: Kernel) -> dict[str, dict[str, Any]]:
    listed = (await kernel.call("kernel.harnesses.list"))["harnesses"]
    return {harness["id"]: harness for harness in listed}


async def test_a_harness_gives_its_mark_among_its_plugins_static_files(tmp_path: Path) -> None:
    plugins = tmp_path / "plugins"
    marked_plugin(plugins, "marked", "mark.svg")
    marked_plugin(plugins, "missing", "gone.svg")
    marked_plugin(plugins, "styled", "notes.css")
    marked_plugin(plugins, "outside", "../plugin.toml")
    kernel = Kernel(tmp_path)
    await kernel.start()

    listed = await harnesses(kernel)

    assert listed["marked"]["mark"] == "/plugins/marked/mark.svg"
    assert {id for id, harness in listed.items() if "mark" in harness} == {
        "marked",
        *BUILT_IN,
    }
    assert {"missing", "styled", "outside"} <= listed.keys()


async def test_each_built_in_harness_gives_its_logo_as_one_solid_shape(tmp_path: Path) -> None:
    kernel = Kernel(tmp_path)
    await kernel.start()

    listed = await harnesses(kernel)

    for id in BUILT_IN:
        assert listed[id]["mark"] == f"/plugins/{id}/mark.svg"
        drawing = (PLUGINS / id / "static" / "mark.svg").read_text()
        assert drawing.startswith(f'<svg xmlns="{SVG}" viewBox="0 0 24 24">')
        assert drawing.count("<path ") == 1
        # Why: the page draws the mark as a mask in the colour of the text, so the drawing
        # gives no colour of its own.
        assert not re.search(r"\b(fill|stroke|style)\b", drawing)


async def test_a_kind_names_its_icon_in_its_file(tmp_path: Path) -> None:
    named = write(tmp_path, "reviewer.md", "---\nname: Reviewer\nicon: review\n---\nReview.\n")
    plain = write(tmp_path, "writer.md", "---\nname: Writer\n---\nWrite.\n")
    unknown = write(tmp_path, "tester.md", "---\nname: Tester\nicon: rocket-ship\n---\nTest.\n")
    wrong = write(tmp_path, "broken.md", "---\nname: Broken\nicon: Big Star\n---\nNo.\n")
    kernel = Kernel(tmp_path)
    async with kernel.running():
        listed = await kinds(kernel)

    assert listed[str(named)]["icon"] == "review"
    assert "icon" not in listed[str(plain)]
    assert listed[str(unknown)]["icon"] == "rocket-ship"
    assert listed[str(wrong)]["state"] == "failed"
    assert listed[str(wrong)]["reason"] == f"{wrong}: 'Big Star' is not an icon name"
    assert listed["helpful-assistant"]["icon"] == "assistant"
    assert "icon" not in listed["general"]


async def test_a_kind_given_by_code_names_its_icon_with_an_attribute(tmp_path: Path) -> None:
    kinds_code = (
        "from dataclasses import dataclass\n"
        "from qoqpit.plugin_api import AGENT_KINDS, Plugin\n"
        "from qoqpit.testing.agent_kinds import FakeAgentKind\n\n"
        "@dataclass(frozen=True)\n"
        "class Iconed(FakeAgentKind):\n"
        "    icon: object = None\n\n"
        "def setup(plugin: Plugin) -> None:\n"
        "    plugin.contribute(AGENT_KINDS, Iconed('charts', icon='chart'))\n"
        "    plugin.contribute(AGENT_KINDS, Iconed('odd', icon=7))\n"
        "    plugin.contribute(AGENT_KINDS, FakeAgentKind('bare'))\n"
    )
    write_plugin(
        tmp_path / "plugins",
        "coded",
        {
            "plugin.toml": manifest("coded", module='"plugin.py"')
            + "\n[contributes.agent-kinds]\n",
            "plugin.py": kinds_code,
        },
    )
    kernel = Kernel(tmp_path)
    async with kernel.running():
        listed = await kinds(kernel)

    assert listed["charts"]["icon"] == "chart"
    assert "icon" not in listed["odd"]
    assert "icon" not in listed["bare"]
    detail = await kernel.call("kernel.agentKinds.get", {"id": "charts"})
    assert detail["icon"] == "chart"
