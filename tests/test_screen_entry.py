"""A screen's entry is served with its own stylesheets and modules put into it, the client's
among them, so that its sandboxed frame needs no request of its own; the policy allows
exactly what was put in, by hash, and stays as narrow as for any other file."""

import base64
import hashlib
import json
import re
from collections.abc import Iterator
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from qoqpit.kernel.api.web import CLIENT_FILE, create_app
from qoqpit.kernel.core import Kernel
from qoqpit.kernel.screen_entry import entry_document
from qoqpit.testing.screens import FAKE_FILES
from tests.plugin_folders import manifest, write_plugin
from tests.test_screens import OWN_PAGE, PORT, screen

INLINE = re.compile(r"<(script|style)([^>]*)>(.*?)</\1>", re.DOTALL)


def sha(algorithm: str, text: str) -> str:
    digest = hashlib.new(algorithm, text.encode()).digest()
    return f"'{algorithm}-{base64.b64encode(digest).decode()}'"


def decoded(address: str) -> str:
    assert address.startswith("data:text/javascript;base64,")
    return base64.b64decode(address.split(",", 1)[1]).decode()


def policy_of(answer_policy: str) -> dict[str, list[str]]:
    return {
        name: sources for name, *sources in (part.split(" ") for part in answer_policy.split("; "))
    }


@pytest.fixture
def board(tmp_path: Path) -> Iterator[TestClient]:
    files = {f"web/{name}": text for name, text in FAKE_FILES.items()}
    files["web/parts/clock.js"] = (
        "import { words } from '../words.js';\nexport const clock = () => words;\n"
    )
    files["web/fake.js"] = (
        FAKE_FILES["fake.js"] + "export const later = () => import('./parts/clock.js');\n"
    )
    write_plugin(
        tmp_path / "plugins",
        "board",
        {"plugin.toml": manifest("board", static='"web"') + screen()} | files,
    )
    with TestClient(create_app(Kernel(tmp_path), PORT), base_url=OWN_PAGE) as client:
        yield client


def test_the_entry_carries_its_stylesheet_and_modules_and_loads_nothing_itself(
    board: TestClient,
) -> None:
    answer = board.get("/plugins/board/fake.html")

    assert answer.status_code == 200
    assert answer.headers["content-type"] == "text/html; charset=utf-8"
    assert "<link" not in answer.text
    assert " src=" not in answer.text
    inline = INLINE.findall(answer.text)
    assert [(tag, attributes) for tag, attributes, _ in inline] == [
        ("style", ""),
        ("script", ' type="importmap"'),
        ("script", ' type="module"'),
    ]
    (_, _, style), (_, _, import_map), (_, _, entry) = inline
    assert style == FAKE_FILES["fake.css"]
    assert entry == 'import "screen:fake.js";'
    imports = json.loads(import_map)["imports"]
    assert set(imports) == {
        "screen:fake.js",
        "screen:words.js",
        "screen:parts/clock.js",
        "screen:/screen-client.js",
    }
    main = decoded(imports["screen:fake.js"])
    assert "import { connect } from 'screen:/screen-client.js';" in main
    assert "import { words } from 'screen:words.js';" in main
    assert "import('screen:parts/clock.js')" in main
    assert "from 'screen:words.js'" in decoded(imports["screen:parts/clock.js"])
    assert decoded(imports["screen:/screen-client.js"]).startswith(CLIENT_FILE.read_text())


def test_the_policy_allows_by_hash_exactly_what_was_put_in(board: TestClient) -> None:
    answer = board.get("/plugins/board/fake.html")
    (_, _, style), (_, _, import_map), (_, _, entry) = INLINE.findall(answer.text)
    modules = json.loads(import_map)

    policy = policy_of(answer.headers["content-security-policy"])
    own = [f"{OWN_PAGE}/plugins/board/", f"{OWN_PAGE}/screen-client.js"]
    integrity = [f"'{value}'" for value in modules["integrity"].values()]
    assert policy["script-src"] == [
        *own,
        sha("sha256", import_map),
        sha("sha256", entry),
        *integrity,
    ]
    assert integrity == [
        f"{sha('sha384', decoded(address))}" for address in modules["imports"].values()
    ]
    assert set(modules["integrity"]) == set(modules["imports"].values())
    assert policy["style-src"] == [f"{OWN_PAGE}/plugins/board/", sha("sha256", style)]
    assert policy["default-src"] == ["'none'"]
    assert policy["connect-src"] == [f"{OWN_PAGE}/plugins/board/"]
    assert policy["frame-ancestors"] == [OWN_PAGE]
    assert policy["sandbox"] == ["allow-scripts"]
    for directive in ("script-src", "style-src", "connect-src"):
        for source in policy[directive]:
            assert source.startswith((OWN_PAGE, "'sha256-", "'sha384-")), source
    assert "allow-same-origin" not in answer.headers["content-security-policy"]


def test_other_files_are_served_as_they_are(board: TestClient) -> None:
    answer = board.get("/plugins/board/fake.js")

    assert (
        answer.text
        == FAKE_FILES["fake.js"] + "export const later = () => import('./parts/clock.js');\n"
    )
    assert "sha256" not in answer.headers["content-security-policy"]


def test_what_is_not_the_screens_own_is_left_as_it_is(tmp_path: Path) -> None:
    files = tmp_path / "web"
    files.mkdir()
    (files / "entry.html").write_text(
        "<!doctype html>\n<head>\n"
        "<link rel='stylesheet' href='https://cdn.example.com/x.css'>\n"
        "<link rel='stylesheet' href='odd.css' media='print'>\n"
        "<link rel='stylesheet' href='closing.css'>\n"
        "<script type='module' src='https://cdn.example.com/x.js'></script>\n"
        "<script src='classic.js'></script>\n</head>\n<body></body>\n"
    )
    (files / "odd.css").write_text("p {\r\n  color: red;\r\n}\r\n")
    (files / "closing.css").write_text("p::after { content: '</style>'; }\n")
    (files / "classic.js").write_text("document.title = 'Classic';\n")

    entry = entry_document(files, "entry.html", CLIENT_FILE)

    assert entry is not None
    assert entry.html == (
        "<!doctype html>\n<head>\n"
        "<link rel='stylesheet' href='https://cdn.example.com/x.css'>\n"
        '<style media="print">p {\n  color: red;\n}\n</style>\n'
        "<link rel='stylesheet' href='closing.css'>\n"
        "<script type='module' src='https://cdn.example.com/x.js'></script>\n"
        "<script src='classic.js'></script>\n</head>\n<body></body>\n"
    )
    assert entry.scripts == ()
    assert entry.styles == (sha("sha256", "p {\n  color: red;\n}\n"),)
