"""The models Codex makes available from its CLI."""

import json
from contextlib import suppress
from typing import Any

import anyio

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


async def read_models(program: str = "codex") -> tuple[Model, ...]:
    """The listed models, or none. Cancelled, it kills `codex debug models`, and once it has
    returned nothing of it is left running or still to start."""
    try:
        with anyio.fail_after(30):
            done = await anyio.run_process([program, "debug", "models"], check=False)
    except (OSError, TimeoutError):
        return ()
    return listed(done.stdout) if done.returncode == 0 else ()
