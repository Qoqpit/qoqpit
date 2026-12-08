"""The mark a harness plugin gives its harness, which the page shows on a session's row.

A harness with a `mark` names an SVG drawing among its plugin's static files, drawn in
the colour of the text. A harness without one, or whose mark is not such a file, is
marked by the page with the letters of its name, so that neither the kernel nor the page
holds a harness's name or picture.
"""

from collections.abc import Callable
from pathlib import Path, PurePosixPath
from typing import Protocol, runtime_checkable

from qoqpit.kernel.harnesses import Harness
from qoqpit.kernel.kinds import Contribution
from qoqpit.kernel.screens import address, static_file


@runtime_checkable
class MarkedHarness(Protocol):
    """A harness that gives its mark: the path of an SVG drawing among its plugin's static
    files, or None."""

    @property
    def mark(self) -> str | None: ...


def mark_address(
    contribution: Contribution[Harness], static: Callable[[str], tuple[Path, list[str]] | None]
) -> str | None:
    """Where the kernel serves the mark of a contributed harness, given `static`, which
    finds a plugin's static files; None when it gives none that is served."""
    harness, plugin = contribution.implementation, contribution.plugin
    mark = harness.mark if isinstance(harness, MarkedHarness) else None
    if not isinstance(mark, str) or PurePosixPath(mark).suffix != ".svg":
        return None
    files = static(plugin)
    return None if files is None or static_file(files[0], mark) is None else address(plugin, mark)
