"""A note as a PDF, made on the computer the kernel runs on by a Chromium-family browser
found there, with nothing sent elsewhere.

The browser prints a document the kernel writes into a folder of its own: the note's
content in the note style of the page (`NOTE_STYLE` of note-document.js) with the light
theme's tokens (the first `:root` of tokens.css), on A4, without change marks, under its
title and the date of its version. The document's policy allows no script and loads
nothing but its own pictures (the note's content holds no script to begin with), the
browser runs with a proxy that leads nowhere and no background traffic, in its sandbox
unless the computer has none to give it (as in a container), and the folder goes once the
PDF is read.
"""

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

from qoqpit.kernel.api.table import ApiModel
from qoqpit.kernel.note_records import Note
from qoqpit.kernel.session_records import refused
from qoqpit.kernel.settings import Setting

PAGE = Path(str(files("qoqpit") / "page"))
WAIT = 120.0
"""Seconds the browser has to print a note."""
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
UNSANDBOXED: set[str] = set()
"""The browsers whose sandbox this computer could not start, run without it from then on."""

PDF_BROWSER = Setting(
    name="pdfBrowser",
    value_type=str,
    default="",
    label="Browser for PDFs",
    description=(
        "The Chromium-family browser on the kernel's computer that makes a note's PDF, as "
        "a path. Empty finds Chromium, Chrome or Edge by itself."
    ),
    order=26,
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


def arguments(browser: str, folder: Path, *, sandbox: bool = True) -> list[str]:
    """The browser's command line: headless, with no network and a profile of
    its own in `folder`, printing note.html there to note.pdf; without its sandbox when
    `sandbox` is False or the kernel runs as root, where the sandbox cannot start."""
    root = hasattr(os, "geteuid") and os.geteuid() == 0
    return [
        browser,
        "--headless",
        "--disable-gpu",
        *([] if sandbox and not root else ["--no-sandbox"]),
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


async def printing(command: list[str], folder: Path) -> CompletedProcess[bytes]:
    """The browser run once on `command` in `folder`, where anything it leaves goes with
    the folder; refused when it does not start or finish."""
    try:
        with anyio.fail_after(WAIT):
            return await anyio.run_process(command, check=False, cwd=folder)
    except TimeoutError:
        raise refused(f"the browser did not make the PDF within {WAIT:g} s") from None
    except OSError as error:
        raise refused(f"the browser for PDFs did not start: {error}") from None


async def make_pdf(note: Note, chosen: str, scratch: Path | None) -> NotePdf:
    """The note as a PDF, made by the browser in a folder under `scratch` (the data
    directory's, or the system's when None), which goes once it is read; refused with the
    reason when it cannot be made."""
    browser = find_browser(chosen)
    if scratch is not None:
        await anyio.to_thread.run_sync(lambda: scratch.mkdir(parents=True, exist_ok=True))
    with tempfile.TemporaryDirectory(prefix="pdf-", dir=scratch) as name:
        folder = Path(name)
        page = document(note)
        await anyio.to_thread.run_sync((folder / "note.html").write_text, page, "utf-8")
        sandbox = browser not in UNSANDBOXED
        done = await printing(arguments(browser, folder, sandbox=sandbox), folder)
        if sandbox and b"No usable sandbox" in done.stderr:
            UNSANDBOXED.add(browser)
            done = await printing(arguments(browser, folder, sandbox=False), folder)
        printed = folder / "note.pdf"
        if not printed.is_file() or printed.stat().st_size == 0:
            said = done.stderr.decode(errors="replace").strip().splitlines()[-3:]
            reason = "the browser made no PDF" + (": " + " ".join(said) if said else "")
            raise refused(reason, id=note.id)
        data = await anyio.to_thread.run_sync(printed.read_bytes)
    return NotePdf(name=file_name(note), data=b64encode(data).decode())
