"""A screen's entry document, with the stylesheets and modules it loads put into it.

A screen's frame is sandboxed, so its document has no origin of its own and the browser
sends what the frame asks for without the page's credentials. Behind an address that asks
for them, such as a forwarded port only its owner may open, every file the frame asks for
itself is refused; only the entry, which the page opens, arrives. So the kernel serves the
entry with the screen's own stylesheets as `<style>` elements and its module scripts, the
client's among them, as `data:` addresses in an import map, each under a name of its own
(`screen:<path>`, the client `screen:/screen-client.js`) that the imports written in them
are renamed to. The policy allows each by its hash, the modules by the integrity the map
gives them, and nothing more: the frame needs no request of its own to start.
"""

import base64
import hashlib
import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from html import escape
from html.parser import HTMLParser
from pathlib import Path, PurePosixPath

from qoqpit.kernel.screens import CLIENT, static_file

IMPORT = re.compile(
    r"""(?:\bimport\s*(?:[\w*{}\s,$]+\sfrom\s*)?|\bexport\s*[\w*{}\s,$]+\sfrom\s*|\bimport\s*\(\s*)"""
    r"""['"]([^'"]+)['"]"""
)
"""The modules a script imports, statically or by `import()` of a written name."""
NAME = "screen:"
"""The start of a module's name in the entry's import map."""
CLIENT_NAME = NAME + CLIENT
MODULES = (".js", ".mjs")


def own_file(files: Path, base: PurePosixPath, address: str) -> Path | None:
    """The file of `files` that `address`, written in the file at `base`, names."""
    if re.match(r"^[a-z][a-z0-9+.-]*:|^/", address, re.IGNORECASE):
        return None
    written = re.split(r"[#?]", address, maxsplit=1)[0]
    parts: list[str] = []
    for part in (base.parent / written).parts:
        if part == "..":
            if not parts:
                return None
            parts.pop()
        elif part != ".":
            parts.append(part)
    return static_file(files, "/".join(parts)) if parts else None


def _hash(algorithm: str, text: str) -> str:
    digest = hashlib.new(algorithm, text.encode()).digest()
    return f"{algorithm}-{base64.b64encode(digest).decode()}"


def _text(file: Path) -> str | None:
    try:
        text = file.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError):
        return None
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _inert(text: str) -> str:
    """JSON or a module name that cannot end the element it is written in."""
    return text.replace("<", "\\u003c")


@dataclass
class _Modules:
    """The modules the entry loads, each read once and renamed to its `screen:` name."""

    files: Path
    client: Path
    addresses: dict[str, str] = field(default_factory=dict)
    """Each module's name and its `data:` address."""

    def name(self, base: PurePosixPath, address: str) -> str | None:
        """The name of the module `address`, written in the file at `base`, with its
        imports and theirs read; None for a module from elsewhere or one not read."""
        if address == CLIENT:
            file, name = self.client, CLIENT_NAME
        else:
            found = own_file(self.files, base, address)
            if found is None or found.suffix not in MODULES:
                return None
            file, name = found, NAME + found.relative_to(self.files).as_posix()
        if name not in self.addresses:
            text = _text(file)
            if text is None:
                return None
            self.addresses[name] = ""
            own = PurePosixPath(name.removeprefix(NAME))
            renamed = text if file == self.client else self.renamed(own, text)
            # Why: a name of its own keeps two files of the same text two modules, as they
            # are when loaded by their addresses, and names the module in the browser's tools.
            renamed += f"\n//# sourceURL={name}\n"
            encoded = base64.b64encode(renamed.encode()).decode()
            self.addresses[name] = f"data:text/javascript;base64,{encoded}"
        return name

    def renamed(self, base: PurePosixPath, script: str) -> str:
        def rename(found: re.Match[str]) -> str:
            name = self.name(base, found[1])
            if name is None:
                return found[0]
            start, end = found.start(1) - found.start(), found.end(1) - found.start()
            return found[0][:start] + name + found[0][end:]

        return IMPORT.sub(rename, script)

    def import_map(self) -> tuple[str, list[str]]:
        """The import map's JSON and the integrity it gives each module."""
        imports = {name: address for name, address in self.addresses.items() if address}
        integrity = {
            address: _hash("sha384", base64.b64decode(address.split(",", 1)[1]).decode())
            for address in imports.values()
        }
        text = _inert(json.dumps({"imports": imports, "integrity": integrity}))
        return text, list(integrity.values())


@dataclass(frozen=True)
class Entry:
    """The entry document and the hash sources its policy allows."""

    html: str
    scripts: tuple[str, ...] = ()
    """Hash sources of its inline scripts and of the modules its import map gives."""
    styles: tuple[str, ...] = ()
    """Hash sources of its `<style>` elements."""


class _Edits(HTMLParser):
    """The elements of the entry to replace, by where they are in its text."""

    def __init__(self, text: str, replace: Callable[[str, dict[str, str]], str | None]) -> None:
        super().__init__(convert_charrefs=True)
        self.lines = [0, *(found.end() for found in re.finditer("\n", text))]
        self.replace = replace
        self.edits: list[tuple[int, int, str]] = []
        self.script: tuple[int, str] | None = None
        self.text = text

    def position(self) -> int:
        line, column = self.getpos()
        return self.lines[line - 1] + column

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = {name: value or "" for name, value in attrs}
        start = self.position()
        end = start + len(self.get_starttag_text() or "")
        replacement = self.replace(tag, values)
        if replacement is None:
            return
        if tag == "script":
            self.script = (start, replacement)
        else:
            self.edits.append((start, end, replacement))

    def handle_endtag(self, tag: str) -> None:
        if tag == "script" and self.script is not None:
            start, replacement = self.script
            end = self.text.find(">", self.position()) + 1
            self.edits.append((start, end, replacement))
            self.script = None


def entry_document(files: Path, entry: str, client: Path) -> Entry | None:
    """The entry at the relative path `entry` of `files`, with its own stylesheets and
    module scripts put into it, or None when it is not UTF-8 text; `client` is the client
    module's file."""
    text = _text(files / entry)
    if text is None:
        return None
    base = PurePosixPath(entry)
    modules = _Modules(files, client)
    styles: list[str] = []
    scripts: list[str] = []

    def replace(tag: str, values: dict[str, str]) -> str | None:
        if tag == "link" and "stylesheet" in values.get("rel", "").lower().split():
            file = own_file(files, base, values.get("href", ""))
            css = None if file is None or file.suffix != ".css" else _text(file)
            if css is None or "</style" in css.lower():
                return None
            styles.append(f"'{_hash('sha256', css)}'")
            media = f' media="{escape(values["media"])}"' if values.get("media") else ""
            return f"<style{media}>{css}</style>"
        if tag == "script" and values.get("type", "").strip().lower() == "module":
            name = modules.name(base, values.get("src", ""))
            if name is None:
                return None
            source = f"import {_inert(json.dumps(name))};"
            scripts.append(f"'{_hash('sha256', source)}'")
            asynchronous = " async" if "async" in values else ""
            return f'<script type="module"{asynchronous}>{source}</script>'
        return None

    parser = _Edits(text, replace)
    parser.feed(text)
    parser.close()
    edits = sorted(parser.edits)
    first = next((start for start, _end, new in edits if new.startswith("<script")), None)
    import_map, integrity = modules.import_map()
    parts: list[str] = []
    at = 0
    for start, end, replacement in edits:
        parts.append(text[at:start])
        if start == first:
            parts.append(f'<script type="importmap">{import_map}</script>')
        parts.append(replacement)
        at = end
    parts.append(text[at:])
    if first is not None:
        scripts[:0] = [f"'{_hash('sha256', import_map)}'"]
        scripts += [f"'{value}'" for value in integrity]
    return Entry("".join(parts), tuple(dict.fromkeys(scripts)), tuple(dict.fromkeys(styles)))
