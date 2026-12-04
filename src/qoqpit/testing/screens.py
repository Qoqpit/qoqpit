"""The contract tests every screen passes, and a fake screen.

An implementation runs the suite by naming itself and its plugin's static files in a
subclass:

    class TestMyScreen(ScreenContract):
        @pytest.fixture
        def screen(self) -> Screen:
            return my_screen

        @pytest.fixture
        def files(self) -> Path:
            return MY_PLUGIN / "web"

The suite knows only the contract: `Screen`, its files and the policy they are served
under, which allows the screen its own files and the client module only.
"""

import re
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path, PurePosixPath
from typing import get_args

import pytest

from qoqpit.kernel.screens import CLIENT, ID, TITLE_LIMIT, Screen, Where, read_entry, static_file

FAKE_FILES = {
    "fake.html": (
        "<!doctype html>\n<html lang='en'>\n<head>\n<meta charset='utf-8'>\n<title>Fake</title>\n"
        "<link rel='stylesheet' href='fake.css'>\n<script type='module' src='fake.js'></script>\n"
        "</head>\n<body><p id='said'>Waiting</p></body>\n</html>\n"
    ),
    "fake.js": (
        "import { connect } from '/screen-client.js';\n"
        "import { words } from './words.js';\n\n"
        "const qoqpit = await connect();\n"
        "const { name } = await qoqpit.call('kernel.info');\n"
        "document.getElementById('said').textContent = `${words} ${name}`;\n"
    ),
    "words.js": "export const words = 'Shown by';\n",
    "fake.css": "body { background: var(--surface); color: var(--text); }\n",
    "fake.svg": (
        "<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24'><path d='M4 4h16'/></svg>\n"
    ),
}
"""A screen that names the kernel through the public API, made of synthetic files."""
IMPORT = re.compile(
    r"""(?:\bimport\s*(?:[\w*{}\s,$]+\sfrom\s*)?|\bexport\s*[\w*{}\s,$]+\sfrom\s*|\bimport\s*\(\s*)"""
    r"""['"]([^'"]+)['"]"""
)
"""The modules a script imports, statically or by `import()` of a written name."""


@dataclass(frozen=True)
class FakeScreen:
    id: str = "fake"
    title: str = "Fake"
    icon: str | None = "fake.svg"
    place: Where = "session"
    entry: str = "fake.html"


def write_fake_screen(folder: Path) -> FakeScreen:
    """Write the fake screen's files into `folder` and return the screen."""
    folder.mkdir(parents=True, exist_ok=True)
    for name, text in FAKE_FILES.items():
        (folder / name).write_text(text)
    return FakeScreen()


class _Document(HTMLParser):
    """The addresses an HTML file loads, and what the policy refuses in it."""

    def __init__(self) -> None:
        super().__init__()
        self.addresses: list[str] = []
        self.inline: list[str] = []
        self._script_without_source = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        for attribute in ("src", "href"):
            if values.get(attribute):
                self.addresses.append(str(values[attribute]))
        self.inline += [
            f"{tag} {name}" for name in values if name == "style" or name.startswith("on")
        ]
        if tag == "style":
            self.inline.append("style")
        self._script_without_source = tag == "script" and not values.get("src")

    def handle_endtag(self, tag: str) -> None:
        if tag == "script":
            self._script_without_source = False

    def handle_data(self, data: str) -> None:
        if self._script_without_source and data.strip():
            self.inline.append("script")


def _own(files: Path, base: PurePosixPath, address: str) -> Path | None:
    """The file of `files` that `address`, written in the file at `base`, names."""
    if re.match(r"^[a-z][a-z0-9+.-]*:|^/", address, re.IGNORECASE):
        return None
    written = re.split(r"[#?]", address, maxsplit=1)[0]
    path = base.parent / written
    parts: list[str] = []
    for part in path.parts:
        if part == "..":
            if not parts:
                return None
            parts.pop()
        elif part != ".":
            parts.append(part)
    return static_file(files, "/".join(parts)) if parts else None


def loaded(files: Path, entry: str) -> tuple[list[str], list[str], bool]:
    """What the screen at `entry` loads from outside its files, what it has inline, and
    whether it loads the client."""
    outside: list[str] = []
    client = False
    document = _Document()
    document.feed((files / entry).read_text(encoding="utf-8"))
    inline = document.inline
    waiting = [(PurePosixPath(entry), address) for address in document.addresses]
    seen: set[Path] = set()
    while waiting:
        base, address = waiting.pop()
        if address == CLIENT:
            client = True
            continue
        file = _own(files, base, address)
        if file is None:
            outside.append(address)
            continue
        if file in seen or file.suffix not in (".js", ".mjs"):
            continue
        seen.add(file)
        relative = PurePosixPath(file.relative_to(files).as_posix())
        script = file.read_text(encoding="utf-8")
        waiting += [(relative, found) for found in IMPORT.findall(script)]
    return outside, inline, client


class ScreenContract:
    @pytest.fixture
    def screen(self) -> Screen:
        raise NotImplementedError("a subclass names the implementation in this fixture")

    @pytest.fixture
    def files(self) -> Path:
        raise NotImplementedError("a subclass names its plugin's static files in this fixture")

    def test_follows_the_protocol(self, screen: Screen) -> None:
        assert isinstance(screen, Screen)

    def test_its_id_is_lowercase_letters_digits_and_dashes(self, screen: Screen) -> None:
        assert ID.fullmatch(screen.id)

    def test_its_title_is_one_short_line(self, screen: Screen) -> None:
        assert screen.title.strip()
        assert "\n" not in screen.title
        assert len(screen.title) <= TITLE_LIMIT

    def test_it_appears_in_a_known_place(self, screen: Screen) -> None:
        assert screen.place in get_args(Where)

    def test_its_entry_is_an_html_file_among_its_files(self, screen: Screen, files: Path) -> None:
        assert screen.entry.endswith(".html")
        assert static_file(files, screen.entry) is not None

    def test_its_icon_is_none_or_an_svg_among_its_files(self, screen: Screen, files: Path) -> None:
        if screen.icon is not None:
            assert screen.icon.endswith(".svg")
            assert static_file(files, screen.icon) is not None

    def test_it_is_declared_in_a_manifest_as_it_is(self, screen: Screen, files: Path) -> None:
        fields = ("id", "title", "icon", "place", "entry")
        entry = {field: getattr(screen, field) for field in fields}
        declared = read_entry(entry, files)
        assert {field: getattr(declared, field) for field in fields} == entry

    def test_it_loads_only_its_own_files_and_the_client(self, screen: Screen, files: Path) -> None:
        outside, _inline, _client = loaded(files, screen.entry)
        assert outside == [], "the policy refuses these; a plugin names outside sites in sites"

    def test_it_has_no_inline_script_or_style(self, screen: Screen, files: Path) -> None:
        _outside, inline, _client = loaded(files, screen.entry)
        assert inline == [], "the policy refuses inline scripts and styles; use files"

    def test_it_connects_through_the_client(self, screen: Screen, files: Path) -> None:
        *_, client = loaded(files, screen.entry)
        assert client, "a screen that does not connect within ten seconds is closed"
