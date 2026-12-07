"""The models Codex makes available from its CLI."""

import json
import subprocess
from contextlib import suppress
from typing import Any

from qoqpit.plugin_api import Model


def listed(catalog: bytes) -> tuple[Model, ...]:
    """The models of `codex debug models` that Codex lists for people, once each."""
    models: dict[str, Model] = {}
    with suppress(ValueError, TypeError, AttributeError, KeyError):
        for model in json.loads(catalog)["models"]:
            slug, name = model["slug"], " ".join(str(model.get("display_name") or "").split())
            if model.get("visibility") == "list" and isinstance(slug, str) and slug.strip():
                models.setdefault(slug, Model(slug, name or slug, efforts=efforts(model)))
    return tuple(models.values())


def efforts(model: dict[str, Any]) -> tuple[str, ...]:
    """The reasoning levels Codex's picker offers for the model, lowest first."""
    levels = model.get("supported_reasoning_levels")
    if not isinstance(levels, list):
        return ()
    found = (level.get("effort") for level in levels if isinstance(level, dict))
    return tuple(effort for effort in found if isinstance(effort, str) and effort)


def read_models(program: str = "codex") -> tuple[Model, ...]:
    try:
        done = subprocess.run(  # noqa: S603 - the program and its arguments, no shell
            [program, "debug", "models"], capture_output=True, timeout=30, check=False
        )
    except (OSError, subprocess.TimeoutExpired):
        return ()
    return listed(done.stdout) if done.returncode == 0 else ()
