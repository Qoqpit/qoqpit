"""The CLI's model catalog, authentication check and portable login."""

import os
import runpy
from collections.abc import Callable, Coroutine, Mapping
from pathlib import Path
from typing import Any, cast

from qoqpit.plugin_api import Capabilities, HarnessError, Login, LoginTransfer, Model

TOKEN_VARIABLE = "COPILOT_GITHUB_TOKEN"  # noqa: S105 - the name of the variable, not its value
PAT_PREFIX = "github_pat_"
CATALOG = Path(__file__).with_name("catalog.py")
Listed = tuple[tuple[tuple[str, str, Any], ...], str | None]
read_catalog = cast(
    "Callable[[str, Mapping[str, str]], Coroutine[Any, Any, Listed]]",
    runpy.run_path(str(CATALOG))["read_models"],
)


async def read_models(environment: Mapping[str, str]) -> tuple[tuple[Model, ...], str | None]:
    """The models Copilot lists and the id of the cheapest."""
    listed, cheapest = await read_catalog("copilot", environment)
    return tuple(Model(id, name, efforts=efforts) for id, name, efforts in listed), cheapest


def transfer() -> LoginTransfer:
    token = os.environ.get(TOKEN_VARIABLE, "")
    if not token.startswith(PAT_PREFIX) or token == PAT_PREFIX:
        raise HarnessError(
            "GitHub Copilot has no portable login on this computer; set COPILOT_GITHUB_TOKEN "
            "to a personal fine-grained PAT with Copilot Requests permission."
        )
    return LoginTransfer({TOKEN_VARIABLE: token})


LOGIN = Login(
    ("python3", "-I", "-c", CATALOG.read_text(encoding="utf-8")),
    transfer,
)


def capabilities(models: tuple[Model, ...]) -> Capabilities:
    return Capabilities(
        terminal=True,
        resume=True,
        reports_state=False,
        models=models,
        login=LOGIN,
        stop_waiting_for_permission=True,
        workspace_trust_on_start=True,
    )
