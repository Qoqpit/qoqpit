"""A note as a PDF, made on the computer the kernel runs on, with nothing sent elsewhere.

The kernel writes the note's content in the note style of the page (`NOTE_STYLE` of
note-document.js) with the light theme's tokens (the first `:root` of tokens.css), on A4,
without change marks, under its title and the date of its version; the document's policy
allows no script and loads nothing but its own `data:` pictures, and the note's content
holds no script to begin with. A Chromium-family browser found there or named in the
settings prints it, always in its sandbox, with a proxy that leads nowhere and no
background traffic. Where there is no such browser, or it makes no PDF for any reason (its
sandbox cannot start, as in a container or on a machine without unprivileged user
namespaces, or it fails, stops or does not finish in time), the printer built into Qoqpit
(note_print.py, WeasyPrint) prints it instead; the browser is never tried again without its
sandbox. Each runs as a process of its own with an environment of its own, in a folder that
goes once the PDF is read. What a printing process said goes to the kernel's log, cut to
LOG_LINES lines of LOG_WIDTH characters; a PDF neither can make is refused in one plain
sentence with the way out, never with a printing process's own words.
"""

import logging
import os
import re
import shutil
import sys
import tempfile
from base64 import b64encode
from html import escape
from importlib.resources import files
from pathlib import Path
from subprocess import CompletedProcess

import anyio

from qoqpit.kernel.api.table import ApiModel, RpcError
from qoqpit.kernel.note_records import Note
from qoqpit.kernel.processes import run_process
from qoqpit.kernel.session_records import refused
from qoqpit.kernel.settings import Setting

PAGE = Path(str(files("qoqpit") / "page"))
WAIT = 120.0
"""Seconds a printing process has to print a note."""
BROWSERS = (
    "chromium",
    "chromium-browser",
    "google-chrome",
    "google-chrome-stable",
    "chrome",
    "microsoft-edge",
    "msedge",
)
MAC_BROWSERS = (
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
    "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
)
POLICY = "default-src 'none'; style-src 'unsafe-inline'; img-src data:"
PRINT_STYLE = (
    "@page{size:A4;margin:16mm 14mm}"
    ":root{-webkit-print-color-adjust:exact;print-color-adjust:exact}"
    ":where(body){padding:0;max-width:none}"
    ".q-print-head{margin:0 0 var(--space-9);padding-bottom:var(--space-5);"
    "border-bottom:1px solid var(--line)}"
    ".q-print-title{margin:0;font-size:var(--text-xl);font-weight:600;line-height:1.3}"
    ".q-print-date{margin:var(--space-2) 0 0;color:var(--text-muted);font-size:var(--text-md)}"
    "table,figure,img,svg,pre,blockquote,tr{break-inside:avoid}"
    "h1,h2,h3,h4,h5,h6{break-after:avoid}"
    "table{table-layout:auto}th,td{overflow-wrap:anywhere}"
    "img,svg{max-width:100%;height:auto}"
)
"""What the print adds to the note style: A4, the colours kept, the title and date above,
and tables, pictures and code kept whole on a page where they fit, a table no wider than
the page."""
HIDDEN = re.compile(r"[\x00-\x1f\\/:*?\"<>|]+")
HIDDEN_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
PRINTER = "qoqpit.kernel.note_print"
"""The module of the printer built into Qoqpit, run as a process of its own."""
NO_BROWSER = "this computer has no Chromium, Chrome or Edge"
NO_SANDBOX = (
    "the browser cannot print on this computer, most likely because its sandbox cannot start"
)
WAY_OUT = (
    "install Pango for Qoqpit's printer, or allow Chromium's sandbox (unprivileged user namespaces)"
)
CANNOT = "{why}, and Qoqpit's own printer cannot run here either; {way_out}"
"""The one sentence that says why no PDF can be made, and what to do."""
LOG_LINES = 20
"""The last lines of what a printing process said that the kernel's log keeps."""
LOG_WIDTH = 300
"""The characters of each such line that the kernel's log keeps."""

log = logging.getLogger(__name__)

PDF_BROWSER = Setting(
    name="pdfBrowser",
    value_type=str,
    default="",
    label="Browser for PDFs",
    description=(
        "The Chromium-family browser on the kernel's computer that makes a note's PDF, as "
        "a path. Empty finds Chromium, Chrome or Edge by itself. It runs only in its "
        "sandbox; where it cannot print, the printer built into Qoqpit makes the PDF."
    ),
    order=26,
    section="Other",
)


class NotePdf(ApiModel):
    name: str
    """The file name it is saved under: the note's title and .pdf."""
    data: str
    """The PDF, in base64."""


def file_name(note: Note) -> str:
    """The note's title as a file name, without the characters a file name may not hold."""
    return (HIDDEN.sub("-", note.title).strip(" .-") or note.id) + ".pdf"


def note_style(page: Path = PAGE) -> str:
    """The note style of note-document.js: the quoted parts of its NOTE_STYLE, joined."""
    script = (page / "note-document.js").read_text(encoding="utf-8")
    found = re.search(r"export const NOTE_STYLE = \[(.*?)\]\.join\(''\);", script, re.DOTALL)
    if found is None:
        raise RuntimeError("note-document.js has no NOTE_STYLE")
    return "".join(re.findall(r"'([^'\\]*)'", found.group(1)))


def light_tokens(page: Path = PAGE) -> str:
    """The light theme's tokens: the declarations of the first `:root` of tokens.css."""
    sheet = re.sub(
        r"/\*.*?\*/", "", (page / "tokens.css").read_text(encoding="utf-8"), flags=re.DOTALL
    )
    found = re.search(r":root\s*\{(.*?)\}", sheet, re.DOTALL)
    if found is None:
        raise RuntimeError("tokens.css has no :root")
    return " ".join(found.group(1).split())


def document(note: Note, page: Path = PAGE) -> str:
    """What the browser prints: the note's content under its title and the date of its
    version, in the note style with the light theme, as the page's frame would show it
    with no change marked."""
    written = note.written or note.updated
    local = written.astimezone()
    when = f"{local.day} {local:%B %Y, %H:%M}"
    style = f":root{{{light_tokens(page)} --note-scheme:light}}{note_style(page)}{PRINT_STYLE}"
    head = (
        f'<header class="q-print-head"><p class="q-print-title">{escape(note.title)}</p>'
        f'<p class="q-print-date">Version {note.version} · {when}</p></header>'
    )
    return (
        f'<!doctype html><html data-theme="light"><head><meta charset="utf-8">'
        f'<meta http-equiv="Content-Security-Policy" content="{POLICY}">'
        f"<title>{escape(note.title)}</title><style>{style}</style></head>"
        f"<body>{head}{note.content}</body></html>"
    )


def find_browser(chosen: str) -> str:
    """The browser to print with: the one chosen in the settings, else one found here."""
    if chosen.strip():
        path = shutil.which(chosen.strip()) or chosen.strip()
        if not Path(path).is_file():
            raise refused(f"the browser for PDFs, {chosen.strip()}, is not on this computer")
        return path
    for name in BROWSERS:
        if found := shutil.which(name):
            return found
    for path in MAC_BROWSERS if sys.platform == "darwin" else ():
        if Path(path).is_file():
            return path
    raise refused(
        "this computer has no Chromium, Chrome or Edge to make the PDF with; install one, "
        "or name its path in Settings as the browser for PDFs"
    )


def environment(folder: Path) -> dict[str, str]:
    """The whole environment a printing process gets: a plain PATH, its home and caches in
    `folder`, and UTF-8; nothing of the kernel's own, so no credential of it."""
    own = {
        "PATH": os.defpath,
        "HOME": str(folder),
        "TMPDIR": str(folder),
        "XDG_CONFIG_HOME": str(folder / "config"),
        "XDG_CACHE_HOME": str(folder / "cache"),
        "LANG": "C.UTF-8",
    }
    if os.name == "nt":
        own["SYSTEMROOT"] = os.environ.get("SYSTEMROOT", r"C:\Windows")
    return own


def arguments(browser: str, folder: Path) -> list[str]:
    """The browser's command line: headless and in its sandbox, which it is never run
    without, with no network and a profile of its own in `folder`, printing note.html there
    to note.pdf."""
    return [
        browser,
        "--headless",
        "--disable-gpu",
        "--disable-breakpad",
        "--proxy-server=127.0.0.1:9",
        "--proxy-bypass-list=<-loopback>",
        "--disable-background-networking",
        "--disable-component-update",
        "--disable-default-apps",
        "--disable-extensions",
        "--disable-sync",
        "--no-default-browser-check",
        "--no-first-run",
        "--no-pdf-header-footer",
        f"--user-data-dir={folder / 'profile'}",
        f"--print-to-pdf={folder / 'note.pdf'}",
        (folder / "note.html").as_uri(),
    ]


def printer(folder: Path) -> list[str]:
    """The command line of the printer built into Qoqpit, which reads the document as text
    on its standard input and writes note.pdf in `folder`."""
    return [sys.executable, "-I", "-m", PRINTER, str(folder / "note.pdf")]


async def printing(
    command: list[str], folder: Path, page: str | None = None
) -> CompletedProcess[bytes]:
    """`command` run once in `folder`, where anything it leaves goes with the folder, with
    only its own environment and `page` on its standard input; refused when it does not
    start or finish in time."""
    given = None if page is None else page.encode()
    try:
        with anyio.fail_after(WAIT):
            return await run_process(command, data=given, cwd=folder, env=environment(folder))
    except TimeoutError:
        raise refused(f"the PDF was not made within {WAIT:g} s") from None
    except OSError as error:
        raise refused(f"the program that makes the PDF did not start: {error}") from None


def said(text: str) -> str:
    """What a printing process said, for the kernel's log: its last LOG_LINES lines, each
    cut to LOG_WIDTH characters, without control characters. Its environment holds nothing
    of the kernel's (`environment`), so it can say no credential of it."""
    lines = [HIDDEN_CONTROL.sub(" ", line)[:LOG_WIDTH] for line in text.strip().splitlines()]
    return " | ".join(line.strip() for line in lines[-LOG_LINES:] if line.strip())


async def attempt(command: list[str], folder: Path, page: str | None = None) -> str | None:
    """None when `command`, run as `printing` runs it, made note.pdf in `folder`; else what
    went wrong, for the kernel's log only."""
    try:
        done = await printing(command, folder, page)
    except RpcError as error:
        return str(error.data["reason"])
    if made(folder / "note.pdf"):
        return None
    return said(done.stderr.decode(errors="replace")) or f"exit {done.returncode}"


async def make_pdf(note: Note, chosen: str, scratch: Path | None) -> NotePdf:
    """The note as a PDF, made in a folder under `scratch` (the data directory's, or the
    system's when None), which goes once it is read: by a Chromium-family browser in its
    sandbox, else, where there is none or it makes none, by the printer built into Qoqpit;
    refused in one plain sentence with the way out when neither can make it, what they said
    going to the kernel's log."""
    browser = None
    try:
        browser = find_browser(chosen)
    except RpcError:
        if chosen.strip():
            raise
    if scratch is not None:
        await anyio.to_thread.run_sync(lambda: scratch.mkdir(parents=True, exist_ok=True))
    with tempfile.TemporaryDirectory(prefix="pdf-", dir=scratch) as name:
        folder = Path(name)
        page = document(note)
        why: str | None = NO_BROWSER
        if browser is not None:
            await anyio.to_thread.run_sync((folder / "note.html").write_text, page, "utf-8")
            why = None
            if failed := await attempt(arguments(browser, folder), folder):
                log.warning("the browser %s made no PDF of note %s: %s", browser, note.id, failed)
                why = NO_SANDBOX
        if why is not None and (failed := await attempt(printer(folder), folder, page)):
            log.warning("the built-in printer made no PDF of note %s: %s", note.id, failed)
            raise refused(CANNOT.format(why=why, way_out=WAY_OUT), id=note.id)
        data = await anyio.to_thread.run_sync((folder / "note.pdf").read_bytes)
    return NotePdf(name=file_name(note), data=b64encode(data).decode())


def made(printed: Path) -> bool:
    return printed.is_file() and printed.stat().st_size > 0
