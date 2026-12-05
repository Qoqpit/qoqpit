"""Offer Codex's own file-based ChatGPT login without exposing its contents."""

import runpy
from pathlib import Path
from typing import TYPE_CHECKING, cast

from qoqpit.plugin_api import HarnessError, Login, LoginTransfer

if TYPE_CHECKING:
    from collections.abc import Callable

SOURCE = Path(__file__).with_name("login_files.py")
SCRIPT = SOURCE.read_bytes()
SERVICE = runpy.run_path(str(SOURCE))
codex_directory = cast("Callable[[Path], Path]", SERVICE["codex_directory"])
native_file_account = cast("Callable[[Path], bool]", SERVICE["native_file_account"])
chatgpt_file = cast("Callable[[Path], bytes]", SERVICE["chatgpt_file"])


def transfer() -> LoginTransfer:
    try:
        home = codex_directory(Path.home() / ".codex")
        if native_file_account(home):
            return LoginTransfer(
                files={"install.py": SCRIPT, "auth.json": chatgpt_file(home / "auth.json")},
                installer=("python3", "-I", "{files}/install.py", "{files}/auth.json"),
            )
    except (OSError, ValueError, TypeError):
        pass
    raise HarnessError("Codex has no portable file-based ChatGPT login on this computer.")


LOGIN = Login(("python3", "-I", "-c", SCRIPT.decode("utf-8")), transfer)
