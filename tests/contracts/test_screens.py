"""Every screen runs the same contract suite: the fake, and the guide's example screens."""

from pathlib import Path

import anyio
import pytest

from qoqpit.kernel.core import Kernel
from qoqpit.kernel.plugins import BUILT_IN
from qoqpit.kernel.screens import SCREENS, Screen
from qoqpit.testing.screens import ScreenContract, loaded, write_fake_screen
from tests.plugin_folders import write_guide_examples


class TestFakeScreen(ScreenContract):
    @pytest.fixture
    def files(self, tmp_path: Path) -> Path:
        return tmp_path / "web"

    @pytest.fixture
    def screen(self, files: Path) -> Screen:
        return write_fake_screen(files)


class TestTheGuidesScreens(ScreenContract):
    """Real screens, made by following only docs/plugins.md, as the kernel read them."""

    @pytest.fixture
    def files(self, tmp_path: Path) -> Path:
        return tmp_path / "plugins" / "overview" / "web"

    @pytest.fixture(params=["overview", "overview-details"])
    def screen(self, request: pytest.FixtureRequest, tmp_path: Path) -> Screen:
        write_guide_examples(tmp_path / "plugins")
        kernel = Kernel(tmp_path)
        anyio.run(kernel.start)
        screen: Screen = kernel.contributions.of(SCREENS)[request.param].implementation
        return screen


class TestTasksScreen(ScreenContract):
    @pytest.fixture
    def files(self) -> Path:
        return BUILT_IN / "tasks" / "static"

    @pytest.fixture
    def screen(self) -> Screen:
        kernel = Kernel()
        anyio.run(kernel.start)
        return kernel.contributions.of(SCREENS)["tasks"].implementation


def test_the_suite_finds_the_client_through_the_scripts(tmp_path: Path) -> None:
    (tmp_path / "screen.html").write_text("<script type='module' src='own.js'></script>")
    (tmp_path / "own.js").write_text("import { connect } from '/screen-client.js';\n")

    assert loaded(tmp_path, "screen.html") == ([], [], True)


@pytest.mark.parametrize(
    ("html", "outside", "inline"),
    [
        (
            "<script src='https://cdn.example.com/x.js'></script>",
            ["https://cdn.example.com/x.js"],
            [],
        ),
        (
            "<link rel='stylesheet' href='/plugins/other/style.css'>",
            ["/plugins/other/style.css"],
            [],
        ),
        ("<img src='../../secret.svg'>", ["../../secret.svg"], []),
        ("<img src='missing.svg'>", ["missing.svg"], []),
        ("<script>alert(1)</script><style>p{}</style>", [], ["script", "style"]),
        ("<p style='color: red' onclick='go()'>Hi</p>", [], ["p style", "p onclick"]),
        ("<script type='module' src='own.js'></script>", ["//cdn.example.com/m.js"], []),
    ],
)
def test_the_suite_finds_what_the_policy_refuses(
    tmp_path: Path, html: str, outside: list[str], inline: list[str]
) -> None:
    (tmp_path / "screen.html").write_text(html)
    (tmp_path / "own.js").write_text("import '//cdn.example.com/m.js';\n")

    assert loaded(tmp_path, "screen.html") == (outside, inline, False)
