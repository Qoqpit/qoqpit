"""Screens: the manifest's rules, the list in the API, and serving a plugin's static files
under an address of that plugin only, with the policy that keeps a screen to them."""

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from qoqpit.kernel.api.screen_files import screen_policy
from qoqpit.kernel.api.web import PAGE_POLICY, create_app
from qoqpit.kernel.core import Kernel
from qoqpit.testing.screens import FAKE_FILES
from tests.plugin_folders import manifest, write_guide_examples, write_plugin

pytestmark = pytest.mark.anyio

PORT = 7801
OWN_PAGE = f"http://127.0.0.1:{PORT}"
SCREEN = '\n[[contributes.screens.entries]]\nid = "{id}"\nplace = "{place}"\n'


def screen(id: str = "board", place: str = "sidebar", **lines: str) -> str:
    lines = {"title": '"Board"'} | lines
    entry = SCREEN.format(id=id, place=place)
    entry += "".join(f"{key} = {value}\n" for key, value in lines.items())
    return entry if "entry" in lines else entry + 'entry = "fake.html"\n'


def plugin_with_screens(plugins: Path, id: str, *screens: str, **lines: str | None) -> Path:
    lines = {"static": '"web"', **lines}
    text = manifest(id, **{key: value for key, value in lines.items() if value is not None})
    text += "".join(screens)
    return write_plugin(
        plugins, id, {"plugin.toml": text} | {f"web/{n}": t for n, t in FAKE_FILES.items()}
    )


async def started(data: Path) -> Kernel:
    kernel = Kernel(data)
    await kernel.start()
    return kernel


async def plugin(kernel: Kernel, id: str) -> dict[str, Any]:
    listing = await kernel.call("kernel.plugins.list")
    return next(each for each in listing["plugins"] if each["id"] == id)


async def test_the_screens_of_enabled_plugins_are_listed_with_their_addresses(
    tmp_path: Path,
) -> None:
    write_guide_examples(tmp_path / "plugins")
    kernel = await started(tmp_path)

    async def overview_screens() -> list[dict[str, Any]]:
        return [
            entry
            for entry in (await kernel.call("kernel.screens.list"))["screens"]
            if entry["plugin"] == "overview"
        ]

    screens = await overview_screens()
    assert screens == [
        {
            "id": "overview",
            "plugin": "overview",
            "title": "Overview",
            "place": "sidebar",
            "address": "/plugins/overview/overview.html",
            "icon": "/plugins/overview/overview.svg",
        },
        {
            "id": "overview-details",
            "plugin": "overview",
            "title": "Details",
            "place": "session",
            "address": "/plugins/overview/details.html",
            "icon": None,
        },
    ]
    assert (await plugin(kernel, "overview"))["kinds"] == ["screens"]

    await kernel.call("kernel.plugins.disable", {"id": "overview"})
    assert await overview_screens() == []
    await kernel.call("kernel.plugins.enable", {"id": "overview"})
    assert len(await overview_screens()) == 2


@pytest.mark.parametrize(
    ("screens", "lines", "reason"),
    [
        ((screen(),), {"static": None}, "a screen needs the plugin's static files"),
        ((screen(),), {"static": '"../web"'}, "is not inside the plugin folder"),
        ((screen(),), {"static": '"fake"'}, "is not a folder inside the plugin folder"),
        ((screen(entry='"gone.html"'),), {}, "'gone.html' is not a file among the static files"),
        ((screen(entry='"fake.js"'),), {}, "'fake.js' is not a .html file"),
        ((screen(entry='"../plugin.toml"'),), {}, "is not a .html file"),
        ((screen(icon='"fake.css"'),), {}, "'fake.css' is not a .svg file"),
        ((screen(id="Board"),), {}, "id: String should match pattern"),
        ((screen(place="corner"),), {}, "place: Input should be 'sidebar' or 'session'"),
        ((screen(title='"' + "x" * 41 + '"'),), {}, "at most 40 characters"),
        ((screen(title='"  "'),), {}, "the title is blank"),
        ((screen(colour='"red"'),), {}, "colour: Extra inputs are not permitted"),
        ((screen(), screen()), {}, "screens 'board' is already given by"),
        ((), {"sites": '["http://cdn.example.com"]'}, "is not https://host"),
        ((), {"sites": '["https://cdn.example.com/x"]'}, "is not https://host"),
        ((), {"sites": '["https://a.example.com; script-src *"]'}, "is not https://host"),
    ],
)
async def test_a_screen_against_the_rules_fails_its_plugin_with_the_reason(
    tmp_path: Path, screens: tuple[str, ...], lines: dict[str, str | None], reason: str
) -> None:
    plugin_with_screens(tmp_path / "plugins", "board", *screens, **lines)
    kernel = await started(tmp_path)

    failed = await plugin(kernel, "board")
    assert failed["state"] == "failed"
    assert reason in failed["reason"]


async def test_screens_are_written_in_the_manifest_only_for_kinds_that_take_them(
    tmp_path: Path,
) -> None:
    entries = '[[contributes.agent-kinds.entries]]\nid = "x"\n'
    write_plugin(tmp_path / "plugins", "odd", {"plugin.toml": manifest("odd") + entries})
    kernel = await started(tmp_path)

    failed = await plugin(kernel, "odd")
    assert failed["state"] == "failed"
    assert "agent-kinds are not written in the manifest" in failed["reason"]


async def test_two_plugins_cannot_give_the_same_screen(tmp_path: Path) -> None:
    plugin_with_screens(tmp_path / "plugins", "first", screen())
    plugin_with_screens(tmp_path / "plugins", "second", screen())
    kernel = await started(tmp_path)

    assert (await plugin(kernel, "first"))["state"] == "enabled"
    second = await plugin(kernel, "second")
    assert second["state"] == "failed"
    assert "screens 'board' is already given by first" in second["reason"]


async def test_a_plugin_naming_outside_sites_waits_for_the_person_to_enable_it(
    tmp_path: Path,
) -> None:
    plugin_with_screens(
        tmp_path / "plugins", "board", screen(), sites='["https://cdn.example.com"]'
    )
    kernel = await started(tmp_path)

    waiting = await plugin(kernel, "board")
    assert waiting["state"] == "disabled"
    assert waiting["sites"] == ["https://cdn.example.com"]
    assert waiting["kinds"] == ["screens"]
    await kernel.call("kernel.plugins.enable", {"id": "board"})

    again = await started(tmp_path)
    assert (await plugin(again, "board"))["state"] == "enabled"
    await again.call("kernel.plugins.disable", {"id": "board"})
    assert (await plugin(await started(tmp_path), "board"))["state"] == "disabled"


@pytest.fixture
def served(tmp_path: Path) -> Iterator[TestClient]:
    plugins = tmp_path / "plugins"
    write_guide_examples(plugins)
    folder = plugin_with_screens(plugins, "other", screen("other"))
    (folder / "web" / "plugin.py").write_text("print('not served')\n")
    (tmp_path / "secret.css").write_text("secret")
    (folder / "web" / "leak.css").symlink_to(tmp_path / "secret.css")
    write_plugin(plugins, "plain", {"plugin.toml": manifest("plain")})
    with TestClient(create_app(Kernel(tmp_path), PORT), base_url=OWN_PAGE) as client:
        yield client


def test_a_plugins_file_is_served_at_its_own_address_with_the_screen_policy(
    served: TestClient,
) -> None:
    answer = served.get("/plugins/overview/overview.js")

    assert answer.status_code == 200
    assert answer.headers["content-type"] == "text/javascript; charset=utf-8"
    assert "qoqpit.selectSession" in answer.text
    assert answer.headers["x-content-type-options"] == "nosniff"
    assert answer.headers["content-security-policy"] == screen_policy(OWN_PAGE, "overview", [])
    assert "access-control-allow-origin" not in answer.headers


def test_screen_policy_uses_the_external_https_origin_behind_the_gateway(tmp_path: Path) -> None:
    origin = "https://preview.example.test"
    plugin_with_screens(tmp_path / "plugins", "board", screen())
    with TestClient(create_app(Kernel(tmp_path), PORT, browser_origin=origin)) as client:
        screen_path = "/plugins/board/fake.html"
        exterior = client.get(
            screen_path,
            headers={"Host": "preview.example.test", "X-Forwarded-Host": "other.example.test"},
        )
        local = client.get(screen_path, headers={"Host": f"127.0.0.1:{PORT}"})

    assert exterior.status_code == local.status_code == 200
    for answer, address in [(exterior, origin), (local, OWN_PAGE)]:
        policy = answer.headers["content-security-policy"].split("; ")
        scripts = next(part for part in policy if part.startswith("script-src "))
        assert scripts.startswith(
            f"script-src {address}/plugins/board/ {address}/screen-client.js "
        )
        assert f"frame-ancestors {address}" in policy
        assert "sandbox allow-scripts" in policy


def test_the_screen_policy_keeps_a_screen_to_its_own_files_and_the_client() -> None:
    policy = dict(
        part.split(" ", 1)
        for part in screen_policy(OWN_PAGE, "board", ["https://cdn.example.com"]).split("; ")
    )
    own = f"{OWN_PAGE}/plugins/board/ https://cdn.example.com"

    assert policy["default-src"] == "'none'"
    assert policy["script-src"] == f"{own} {OWN_PAGE}/screen-client.js"
    assert policy["connect-src"] == own
    assert policy["style-src"] == own
    assert policy["frame-ancestors"] == OWN_PAGE
    assert policy["sandbox"] == "allow-scripts"
    assert "frame-src 'self'" in PAGE_POLICY


@pytest.mark.parametrize(
    "path",
    [
        "/plugins/overview/plugin.toml",
        "/plugins/overview/../overview/plugin.toml",
        "/plugins/overview/%2e%2e/plugin.toml",
        "/plugins/other/plugin.py",
        "/plugins/other/leak.css",
        "/plugins/other/missing.js",
        "/plugins/plain/plugin.toml",
        "/plugins/nobody/fake.html",
        "/plugins/overview/",
    ],
)
def test_nothing_else_is_served_under_a_plugins_address(served: TestClient, path: str) -> None:
    assert served.get(path).status_code == 404


def test_a_disabled_plugins_files_are_gone_at_once_and_back_when_enabled(
    served: TestClient,
) -> None:
    def call(method: str) -> None:
        body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": {"id": "overview"}}
        assert "result" in served.post("/api/v1", json=body).json()

    call("kernel.plugins.disable")
    assert served.get("/plugins/overview/overview.html").status_code == 404
    call("kernel.plugins.enable")
    assert served.get("/plugins/overview/overview.html").status_code == 200


def test_a_host_that_cannot_be_named_in_the_policy_is_refused(served: TestClient) -> None:
    answer = served.get("/plugins/overview/overview.html", headers={"Host": "a b;c"})
    assert answer.status_code == 400


@pytest.mark.parametrize("path", ["/plugins/overview/overview.js", "/screen-client.js"])
def test_a_sandboxed_screen_may_read_the_screens_files(served: TestClient, path: str) -> None:
    answer = served.get(path, headers={"Origin": "null"})

    assert answer.status_code == 200
    assert answer.headers["access-control-allow-origin"] == "null"


def test_a_sandboxed_screen_reaches_nothing_else(served: TestClient) -> None:
    null = {"Origin": "null"}
    body = {"jsonrpc": "2.0", "id": 1, "method": "kernel.info"}

    assert served.post("/api/v1", json=body, headers=null).status_code == 403
    assert served.get("/", headers=null).status_code == 403
    assert served.get("/app.js", headers=null).status_code == 403
    assert served.request("POST", "/plugins/overview/overview.js", headers=null).status_code == 403
    with (
        pytest.raises(WebSocketDisconnect) as refused,
        served.websocket_connect("/api/v1/ws", headers=null),
    ):
        pass
    assert refused.value.code == 1008


def test_a_foreign_site_may_not_read_the_screens_files(served: TestClient) -> None:
    answer = served.get("/plugins/overview/overview.js", headers={"Origin": "https://example.com"})
    assert answer.status_code == 403
