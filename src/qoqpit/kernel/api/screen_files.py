"""The static files of the plugins' screens, each plugin's at an address of its own.

A screen runs in a sandboxed frame of the page. Its files are served with a policy that
keeps it to its own plugin's files, the client module and the outside sites its manifest
names: it cannot load another plugin's files, the page's, or the API, and it stays
sandboxed even when it is opened on its own.
"""

import re
from collections.abc import Awaitable, Callable, Sequence
from pathlib import Path, PurePosixPath

import anyio
from starlette.requests import Request
from starlette.responses import FileResponse, PlainTextResponse, Response

from qoqpit.kernel.plugins import Plugins
from qoqpit.kernel.screens import CLIENT, FILES, MEDIA_TYPES, static_file

HOST = re.compile(r"([a-z0-9.-]+|\[[0-9a-f:.]+\])(:\d{1,5})?", re.IGNORECASE)
"""A `Host` header that is safe to name in a policy."""


def screen_policy(origin: str, plugin: str, sites: Sequence[str]) -> str:
    """The Content-Security-Policy of a plugin's static files, served at `origin`."""
    own = " ".join([f"{origin}{FILES}{plugin}/", *sites])
    return "; ".join(
        [
            "default-src 'none'",
            f"script-src {own} {origin}{CLIENT}",
            f"style-src {own}",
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


def _found(plugins: Plugins, plugin: str, path: str) -> tuple[Path, list[str]] | None:
    static = plugins.static(plugin)
    if static is None:
        return None
    folder, sites = static
    file = static_file(folder, path)
    return None if file is None else (file, sites)


def screen_files(
    plugins: Plugins, local_origins: frozenset[str], browser_origin: str | None
) -> Callable[[Request], Awaitable[Response]]:
    """The endpoint of `/plugins/{plugin}/{path:path}`: an enabled plugin's static file."""

    async def serve(request: Request) -> Response:
        host = request.headers.get("host", "")
        if not HOST.fullmatch(host):
            return PlainTextResponse("Bad Host", status_code=400)
        plugin, path = request.path_params["plugin"], request.path_params["path"]
        found = await anyio.to_thread.run_sync(_found, plugins, plugin, path)
        if found is None:
            return PlainTextResponse("Not Found", status_code=404)
        file, sites = found
        origin = f"{request.url.scheme}://{host}"
        if browser_origin is not None and origin not in local_origins:
            origin = browser_origin
        headers = {
            "content-security-policy": screen_policy(origin, plugin, sites),
            "x-content-type-options": "nosniff",
            "referrer-policy": "no-referrer",
            "cache-control": "no-cache",
        }
        return FileResponse(
            file, media_type=MEDIA_TYPES[PurePosixPath(path).suffix], headers=headers
        )

    return serve
