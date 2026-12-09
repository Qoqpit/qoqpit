"""The static files of the plugins' screens, each plugin's at an address of its own.

A screen runs in a sandboxed frame of the page. Its files are served with a policy that
keeps it to its own plugin's files, the client module and the outside sites its manifest
names: it cannot load another plugin's files, the page's, or the API, and it stays
sandboxed even when it is opened on its own. An HTML file comes with the screen's own
stylesheets and modules put into it (`screen_entry.py`), which the policy allows by their
hashes, so that the frame starts without a request of its own.
"""

import re
from collections.abc import Awaitable, Callable, Sequence
from pathlib import Path, PurePosixPath

import anyio
from starlette.requests import Request
from starlette.responses import FileResponse, PlainTextResponse, Response

from qoqpit.kernel.plugins import Plugins
from qoqpit.kernel.screen_entry import Entry, entry_document
from qoqpit.kernel.screens import CLIENT, FILES, MEDIA_TYPES, static_file

HOST = re.compile(r"([a-z0-9.-]+|\[[0-9a-f:.]+\])(:\d{1,5})?", re.IGNORECASE)
"""A `Host` header that is safe to name in a policy."""


def screen_policy(
    origin: str,
    plugin: str,
    sites: Sequence[str],
    scripts: Sequence[str] = (),
    styles: Sequence[str] = (),
) -> str:
    """The Content-Security-Policy of a plugin's static files, served at `origin`; an
    entry's `scripts` and `styles` are the hash sources of what was put into it."""
    own = " ".join([f"{origin}{FILES}{plugin}/", *sites])
    return "; ".join(
        [
            "default-src 'none'",
            " ".join([f"script-src {own} {origin}{CLIENT}", *scripts]),
            " ".join([f"style-src {own}", *styles]),
            f"img-src {own} data:",
            f"font-src {own}",
            f"media-src {own}",
            f"connect-src {own}",
            "base-uri 'none'",
            "form-action 'none'",
            f"frame-ancestors {origin}",
            "sandbox allow-scripts",
        ]
    )


def _found(
    plugins: Plugins, plugin: str, path: str, client: Path
) -> tuple[Path, list[str], Entry | None] | None:
    static = plugins.static(plugin)
    if static is None:
        return None
    folder, sites = static
    file = static_file(folder, path)
    if file is None:
        return None
    entry = entry_document(folder, path, client) if file.suffix == ".html" else None
    return file, sites, entry


def screen_files(
    plugins: Plugins, local_origins: frozenset[str], browser_origin: str | None, client: Path
) -> Callable[[Request], Awaitable[Response]]:
    """The endpoint of `/plugins/{plugin}/{path:path}`: an enabled plugin's static file;
    `client` is the file of the client module."""

    async def serve(request: Request) -> Response:
        host = request.headers.get("host", "")
        if not HOST.fullmatch(host):
            return PlainTextResponse("Bad Host", status_code=400)
        plugin, path = request.path_params["plugin"], request.path_params["path"]
        found = await anyio.to_thread.run_sync(_found, plugins, plugin, path, client)
        if found is None:
            return PlainTextResponse("Not Found", status_code=404)
        file, sites, entry = found
        origin = f"{request.url.scheme}://{host}"
        if browser_origin is not None and origin not in local_origins:
            origin = browser_origin
        hashes = (entry.scripts, entry.styles) if entry is not None else ((), ())
        headers = {
            "content-security-policy": screen_policy(origin, plugin, sites, *hashes),
            "x-content-type-options": "nosniff",
            "referrer-policy": "no-referrer",
            "cache-control": "no-cache",
        }
        media_type = MEDIA_TYPES[PurePosixPath(path).suffix]
        if entry is not None:
            return Response(entry.html, media_type=media_type, headers=headers)
        return FileResponse(file, media_type=media_type, headers=headers)

    return serve
