"""Build private bindings from the session's local paths."""

import csv
import io
import stat
from dataclasses import dataclass
from pathlib import Path, PurePath
from typing import NoReturn

from qoqpit.kernel.places import PlaceError


@dataclass(frozen=True)
class Bind:
    source: Path
    target: PurePath
    readonly: bool = False

    def option(self) -> str:
        if (
            not self.target.is_absolute()
            or ".." in self.target.parts
            or self.target == PurePath("/")
        ):
            raise PlaceError("A container binding needs a specific absolute target.")
        _check_source(self.source)
        buffer = io.StringIO()
        csv.writer(buffer).writerow(
            (
                "type=bind",
                f"source={self.source}",
                f"target={self.target}",
                "bind-nonrecursive",
                "bind-propagation=private",
                "ro" if self.readonly else "rw",
            )
        )
        return buffer.getvalue().removesuffix("\r\n")


def _check_path_type(path: Path) -> int:
    mode = path.lstat().st_mode
    if stat.S_ISSOCK(mode):
        raise PlaceError("The session cannot mount a path containing a host socket.")
    if not (stat.S_ISDIR(mode) or stat.S_ISREG(mode) or stat.S_ISLNK(mode)):
        raise PlaceError("The session cannot mount a path containing a special file.")
    return mode


def _walk_error(error: OSError) -> NoReturn:
    raise error


def _check_source(source: Path) -> None:
    try:
        if not source.is_absolute() or source.resolve(strict=True) != source:
            raise PlaceError("The session needs a canonical, absolute mount source.")
        if not stat.S_ISDIR(_check_path_type(source)):
            return
        for folder, _, files in source.walk(on_error=_walk_error):
            for name in files:
                _check_path_type(folder / name)
    except OSError as error:
        raise PlaceError("The session's mount source could not be verified.") from error
