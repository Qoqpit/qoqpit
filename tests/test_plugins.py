import asyncio
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from starlette.testclient import TestClient

from qoqpit.kernel.api.table import INVALID_PARAMS, METHOD_NOT_FOUND, RpcError
from qoqpit.kernel.api.web import create_app
from qoqpit.kernel.core import Kernel
from qoqpit.kernel.setup_lines import SETUP, SetupButton
from tests.plugin_folders import manifest, write_guide_examples, write_plugin

pytestmark = pytest.mark.anyio

AGENT_FILE = "---\nname: Helper\n---\nHelp.\n"
BUILT_IN_KINDS = ["general", "helpful-assistant", "issue-analyst", "qoqpit-engineer"]


async def started(data: Path) -> Kernel:
    kernel = Kernel(data)
    await kernel.start()
    return kernel


def plugins_of(listing: Any) -> dict[str, Any]:
    return {plugin["id"]: plugin for plugin in listing["plugins"]}


async def agent_kind_ids(kernel: Kernel) -> list[str]:
    return [kind["id"] for kind in (await kernel.call("kernel.agentKinds.list"))["agentKinds"]]


async def test_the_guide_examples_load_and_give_what_they_say(tmp_path: Path) -> None:
    examples = [
        "greeting",
        "home-model",
        "overview",
        "queue",
        "quiet-voice",
        "reviewers",
        "standup",
        "tickets",
    ]
    assert write_guide_examples(tmp_path / "plugins") == examples
    kernel = await started(tmp_path)

    plugins = plugins_of(await kernel.call("kernel.plugins.list"))
    assert {plugins[id]["state"] for id in ["basic-agents", *examples]} == {"enabled"}
    assert plugins["home-model"]["contributes"] == {"model-sources": ["home-model"]}
    assert plugins["standup"]["methods"] == ["standup.questions"]
    assert plugins["reviewers"]["contributes"] == {"agent-kinds": ["code-reviewer"]}
    assert plugins["reviewers"]["kinds"] == ["agent-kinds"]
    assert plugins["overview"]["contributes"] == {"screens": ["overview", "overview-details"]}
    assert await agent_kind_ids(kernel) == ["code-reviewer", *BUILT_IN_KINDS, "standup"]
    assert len((await kernel.call("standup.questions"))["questions"]) == 3
    assert plugins["queue"]["contributes"] == {
        "indicators": ["queue.waiting"],
        "problems": ["queue"],
    }
    indicators = (await kernel.call("kernel.indicators.list"))["indicators"]
    assert indicators[-2] == {
        "id": "queue.waiting",
        "label": "Queue",
        "value": "0",
        "detail": "0 jobs wait, of at most 40.",
        "share": 0.0,
        "level": "normal",
        "meaning": None,
    }
    assert plugins["tickets"]["contributes"] == {"setup": ["tickets"]}
    tickets = kernel.contributions.of(SETUP)["tickets"].implementation
    (missing,) = await tickets.lines()
    await kernel.call("kernel.settings.set", {"key": "tickets.token", "value": "secret"})
    (ready,) = await tickets.lines()
    assert (missing.state, missing.todo) == ("missing", "Set the token in the settings of Tickets.")
    assert missing.button == SetupButton(label="Open its settings", page="tickets")
    assert (ready.id, ready.state) == ("tickets.token", "ready")


def test_a_plugin_method_is_called_through_the_api_and_published_under_its_id(
    tmp_path: Path,
) -> None:
    write_guide_examples(tmp_path / "plugins")
    call = {"jsonrpc": "2.0", "id": 1, "method": "standup.questions"}
    with TestClient(create_app(Kernel(tmp_path), 7800)) as client:
        over_http = client.post("/api/v1", json=call).json()
        with client.websocket_connect("/api/v1/ws") as websocket:
            websocket.send_json(call)
            over_websocket = websocket.receive_json()
        schema = client.post("/api/v1", json={**call, "method": "rpc.discover"}).json()["result"]

    assert over_http == over_websocket
    assert over_http["result"]["questions"][0] == "What did you finish?"
    method = next(m for m in schema["methods"] if m["name"] == "standup.questions")
    assert method["summary"] == "The questions a stand-up note answers."
    assert method["result"]["schema"] == {"$ref": "#/components/schemas/Questions"}
    assert "Questions" in schema["components"]["schemas"]


async def test_disabling_withdraws_and_enabling_brings_back_without_a_restart(
    tmp_path: Path,
) -> None:
    write_guide_examples(tmp_path / "plugins")
    kernel = await started(tmp_path)

    disabled = await kernel.call("kernel.plugins.disable", {"id": "standup"})
    assert disabled["state"] == "disabled"
    assert disabled["methods"] == []
    assert "standup" not in await agent_kind_ids(kernel)
    with pytest.raises(RpcError) as error:
        await kernel.call("standup.questions")
    assert error.value.code == METHOD_NOT_FOUND
    discovered = await kernel.call("rpc.discover")
    assert "standup.questions" not in [m["name"] for m in discovered["methods"]]

    enabled = await kernel.call("kernel.plugins.enable", {"id": "standup"})
    assert enabled["state"] == "enabled"
    assert "standup" in await agent_kind_ids(kernel)
    assert len((await kernel.call("standup.questions"))["questions"]) == 3

    await kernel.call("kernel.plugins.disable", {"id": "reviewers"})
    assert await agent_kind_ids(kernel) == [*BUILT_IN_KINDS, "standup"]
    await kernel.call("kernel.plugins.enable", {"id": "reviewers"})
    assert await agent_kind_ids(kernel) == ["code-reviewer", *BUILT_IN_KINDS, "standup"]


@pytest.mark.parametrize(
    ("files", "reason"),
    [
        ({"plugin.toml": "id = [broken"}, "plugin.toml: "),
        (
            {"plugin.toml": manifest("odd", colour='"red"')},
            "colour: Extra inputs are not permitted",
        ),
        ({"plugin.toml": manifest("kernel")}, "'kernel' is reserved"),
        ({"plugin.toml": manifest("odd").replace('"v1"', '"v9"')}, "written for API v9"),
        (
            {"plugin.toml": manifest("odd") + "[contributes.canvases]\n"},
            "unknown kinds ['canvases']",
        ),
        (
            {"plugin.toml": manifest("odd") + '[contributes.agent-kinds]\nfiles = ["*.md"]\n'}
            | {"bad.md": "no front matter"},
            "bad.md: no front matter",
        ),
        ({"plugin.toml": manifest("odd", module='"plugin.py"')}, "plugin.py"),
        (
            {"plugin.toml": manifest("odd", module='"plugin.py"'), "plugin.py": "x = 1\n"},
            "has no setup(plugin)",
        ),
        (
            {"plugin.toml": manifest("odd", module='"../elsewhere.py"')},
            "module: Value error, '../elsewhere.py' is not inside the plugin folder",
        ),
        (
            {"plugin.toml": manifest("odd", module='"/tmp/elsewhere.py"')},
            "'/tmp/elsewhere.py' is not inside the plugin folder",
        ),
        (
            {"plugin.toml": manifest("odd") + '[contributes.agent-kinds]\nfiles = ["../*.md"]\n'},
            "contributes.agent-kinds.files: Value error, '../*.md' is not inside the plugin folder",
        ),
        (
            {"plugin.toml": manifest("odd", module='"agents"'), "agents/x.md": "x"},
            "agents is not a file",
        ),
    ],
)
async def test_an_invalid_plugin_is_listed_as_failed_with_the_file_and_the_reason(
    tmp_path: Path, files: dict[str, str], reason: str
) -> None:
    folder = write_plugin(tmp_path / "plugins", "odd", files)
    kernel = await started(tmp_path)

    failed = plugins_of(await kernel.call("kernel.plugins.list"))["odd"]
    assert failed["state"] == "failed"
    assert str(folder) in failed["reason"]
    assert reason in failed["reason"]
    assert await agent_kind_ids(kernel) == BUILT_IN_KINDS


async def test_a_plugin_whose_setup_fails_leaves_nothing_behind(tmp_path: Path) -> None:
    write_plugin(
        tmp_path / "plugins",
        "half",
        {
            "plugin.toml": manifest("half", module='"plugin.py"')
            + '[contributes.agent-kinds]\nfiles = ["agents/*.md"]\n',
            "agents/helper.md": AGENT_FILE,
            "helper.py": "REASON = 'setup broke'\n",
            "plugin.py": (
                "from qoqpit.plugin_api import NoParams, Plugin\n\n"
                "from .helper import REASON\n\n"
                "def setup(plugin: Plugin) -> None:\n"
                "    @plugin.method('early')\n"
                "    async def early(params: NoParams) -> NoParams:\n"
                "        return params\n\n"
                "    raise RuntimeError(f'{REASON} in {__package__}')\n"
            ),
        },
    )
    kernel = await started(tmp_path)

    half = plugins_of(await kernel.call("kernel.plugins.list"))["half"]
    assert half["state"] == "failed"
    _, marker, package = half["reason"].rpartition("setup broke in ")
    assert marker
    assert package
    assert all(name != package and not name.startswith(f"{package}.") for name in sys.modules)
    assert "half.early" not in kernel.table.methods
    assert await agent_kind_ids(kernel) == BUILT_IN_KINDS


async def test_a_module_gives_only_the_kinds_its_manifest_names(tmp_path: Path) -> None:
    write_plugin(
        tmp_path / "plugins",
        "sly",
        {
            "plugin.toml": manifest("sly", module='"plugin.py"'),
            "plugin.py": (
                "from qoqpit.plugin_api import AGENT_KINDS, Plugin\n"
                "from qoqpit.testing.agent_kinds import FakeAgentKind\n\n"
                "def setup(plugin: Plugin) -> None:\n"
                "    plugin.contribute(AGENT_KINDS, FakeAgentKind())\n"
            ),
        },
    )
    kernel = await started(tmp_path)

    sly = plugins_of(await kernel.call("kernel.plugins.list"))["sly"]
    assert sly["state"] == "failed"
    assert "does not name agent-kinds under contributes" in sly["reason"]


async def test_two_plugins_cannot_share_an_id_or_an_agent_kind(tmp_path: Path) -> None:
    plugins = tmp_path / "plugins"
    kinds = '[contributes.agent-kinds]\nfiles = ["*.md"]\n'
    write_plugin(plugins, "a", {"plugin.toml": manifest("same") + kinds, "helper.md": AGENT_FILE})
    write_plugin(plugins, "b", {"plugin.toml": manifest("same")})
    write_plugin(plugins, "c", {"plugin.toml": manifest("other") + kinds, "helper.md": AGENT_FILE})
    kernel = await started(tmp_path)

    listed = (await kernel.call("kernel.plugins.list"))["plugins"]
    states = {Path(plugin["folder"]).name: plugin for plugin in listed}
    assert states["a"]["state"] == "enabled"
    assert states["b"]["state"] == "failed"
    assert "the id same is already used by" in states["b"]["reason"]
    assert states["c"]["state"] == "failed"
    assert "agent-kinds 'helper' is already given by same" in states["c"]["reason"]


@pytest.mark.parametrize("id", ["late", "renamed"])
async def test_a_fixed_plugin_is_enabled_without_a_restart(tmp_path: Path, id: str) -> None:
    folder = write_plugin(tmp_path / "plugins", "late", {"plugin.toml": "broken"})
    kernel = await started(tmp_path)
    assert plugins_of(await kernel.call("kernel.plugins.list"))["late"]["state"] == "failed"

    (folder / "plugin.toml").write_text(manifest(id))
    enabled = await kernel.call("kernel.plugins.enable", {"id": "late"})

    assert enabled == {**enabled, "id": id, "state": "enabled", "reason": None}
    assert plugins_of(await kernel.call("kernel.plugins.list"))[id]["state"] == "enabled"
    assert "late" not in plugins_of(await kernel.call("kernel.plugins.list")) or id == "late"
    disabled = await kernel.call("kernel.plugins.disable", {"id": enabled["id"]})
    assert disabled["state"] == "disabled"
    assert (await kernel.call("kernel.plugins.enable", {"id": id}))["state"] == "enabled"


async def test_files_that_lead_outside_the_plugin_folder_are_refused(tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "stolen.md").write_text(AGENT_FILE)
    (outside / "plugin.py").write_text("def setup(plugin):\n    pass\n")
    kinds = '[contributes.agent-kinds]\nfiles = ["agents/*.md"]\n'
    linked = write_plugin(
        tmp_path / "plugins", "linked", {"plugin.toml": manifest("linked") + kinds}
    )
    (linked / "agents").mkdir()
    (linked / "agents" / "stolen.md").symlink_to(outside / "stolen.md")
    module = write_plugin(
        tmp_path / "plugins", "module", {"plugin.toml": manifest("module", module='"plugin.py"')}
    )
    (module / "plugin.py").symlink_to(outside / "plugin.py")
    kernel = await started(tmp_path)

    plugins = plugins_of(await kernel.call("kernel.plugins.list"))
    assert plugins["linked"]["state"] == "failed"
    assert plugins["linked"]["reason"].endswith("agents/stolen.md leads outside the plugin folder")
    assert plugins["module"]["state"] == "failed"
    assert plugins["module"]["reason"].endswith("plugin.py leads outside the plugin folder")
    assert await agent_kind_ids(kernel) == BUILT_IN_KINDS


async def test_an_unknown_plugin_is_invalid_params(tmp_path: Path) -> None:
    kernel = await started(tmp_path)

    with pytest.raises(RpcError) as error:
        await kernel.call("kernel.plugins.disable", {"id": "nothing"})
    assert error.value.code == INVALID_PARAMS


@pytest.fixture
def client(tmp_path: Path) -> Iterator[TestClient]:
    write_guide_examples(tmp_path / "plugins")
    with TestClient(create_app(Kernel(tmp_path), 7800)) as client:
        yield client


def test_a_change_of_the_plugin_list_is_an_event(client: TestClient) -> None:
    def call(method: str, params: dict[str, Any]) -> Any:
        body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
        return client.post("/api/v1", json=body).json()

    with client.websocket_connect("/api/v1/ws") as websocket:
        subscribe = {"topics": ["kernel.plugins.changed"]}
        websocket.send_json(
            {"jsonrpc": "2.0", "id": 1, "method": "kernel.subscribe", "params": subscribe}
        )
        websocket.receive_json()
        call("kernel.plugins.disable", {"id": "standup"})
        event = websocket.receive_json()

    assert event["params"]["topic"] == "kernel.plugins.changed"
    assert event["params"]["payload"]["id"] == "standup"
    assert event["params"]["payload"]["state"] == "disabled"


async def test_a_plugin_setting_is_withdrawn_while_disabled_and_kept_across_a_restart(
    tmp_path: Path,
) -> None:
    write_guide_examples(tmp_path / "plugins")
    kernel = await started(tmp_path)
    language = {"key": "greeting.language"}

    listed = await kernel.call("kernel.settings.get", language)
    assert (listed["owner"], listed["value"], listed["choices"]) == (
        "greeting",
        "English",
        ["English", "Polski"],
    )
    await kernel.call("kernel.settings.set", language | {"value": "Polski"})
    assert (await kernel.call("greeting.greet"))["text"] == "Cześć"

    await kernel.call("kernel.plugins.disable", {"id": "greeting"})
    keys = [s["key"] for s in (await kernel.call("kernel.settings.list"))["settings"]]
    assert "greeting.language" not in keys
    assert "greeting.enabled" in keys
    with pytest.raises(RpcError) as error:
        await kernel.call("kernel.settings.get", language)
    assert error.value.code == INVALID_PARAMS

    await kernel.call("kernel.plugins.enable", {"id": "greeting"})
    assert (await kernel.call("kernel.settings.get", language))["value"] == "Polski"
    restarted = await started(tmp_path)
    assert (await restarted.call("greeting.greet"))["text"] == "Cześć"


async def test_a_disabled_plugin_stays_disabled_after_a_restart(tmp_path: Path) -> None:
    write_guide_examples(tmp_path / "plugins")
    kernel = await started(tmp_path)
    await kernel.call("kernel.plugins.disable", {"id": "standup"})

    restarted = await started(tmp_path)
    standup = plugins_of(await restarted.call("kernel.plugins.list"))["standup"]
    assert (standup["state"], standup["methods"]) == ("disabled", [])
    assert "standup" not in await agent_kind_ids(restarted)
    enabled = await restarted.call("kernel.settings.get", {"key": "standup.enabled"})
    assert (enabled["value"], enabled["isSet"]) == (False, True)

    assert (await restarted.call("kernel.plugins.enable", {"id": "standup"}))["state"] == "enabled"
    again = await started(tmp_path)
    assert plugins_of(await again.call("kernel.plugins.list"))["standup"]["state"] == "enabled"
    assert "standup" in await agent_kind_ids(again)


async def test_a_plugin_cannot_declare_the_kernels_enabled_setting(tmp_path: Path) -> None:
    code = (
        "from qoqpit.plugin_api import Setting\n\n"
        "def setup(plugin):\n"
        "    plugin.setting(Setting(name='enabled', value_type=bool, default=True,"
        " label='Enabled', description='Mine.'))\n"
    )
    write_plugin(
        tmp_path / "plugins",
        "greedy",
        {"plugin.toml": manifest("greedy", module='"plugin.py"'), "plugin.py": code},
    )
    kernel = await started(tmp_path)

    greedy = plugins_of(await kernel.call("kernel.plugins.list"))["greedy"]
    assert greedy["state"] == "failed"
    assert "greedy.enabled is kept by the kernel" in greedy["reason"]


async def test_plugin_cleanup_continues_after_a_callback_fails(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    kernel = Kernel(tmp_path)
    closed: list[str] = []

    async def closes_first() -> None:
        closed.append("first")

    async def fails() -> None:
        raise ValueError("test-only-callback-secret")

    async def closes_second() -> None:
        closed.append("second")

    async with kernel.running():
        first = kernel.plugins.record("basic-agents").plugin
        second = kernel.plugins.record("local-place").plugin
        assert first is not None
        assert second is not None
        first.on_close(closes_first)
        first.on_close(fails)
        second.on_close(closes_second)

    assert closed == ["first", "second"]
    assert "plugin basic-agents cleanup failed (ValueError)" in caplog.text
    assert "test-only-callback-secret" not in caplog.text


async def test_plugin_cleanup_propagates_cancellation(tmp_path: Path) -> None:
    kernel = await started(tmp_path)
    plugin = kernel.plugins.record("basic-agents").plugin
    assert plugin is not None

    async def cancelled() -> None:
        raise asyncio.CancelledError

    plugin.on_close(cancelled)
    with pytest.raises(asyncio.CancelledError):
        await plugin.close()
