"""The models Claude Code's own `/model` picker offers on a computer and account.

A row's id is the model its description names, as in "Custom Opus model
(claude-opus-5-5[1m])", or else the value Claude Code itself selects for the row; it is
never built from the row's label. A row named by family, "Opus" beside "Opus 5.5 · Best
for…", is named by its description, and the "Default" row is the page's default model.
A row's efforts are the levels its `supportedEffortLevels` names.
"""

import json
import re
from pathlib import Path

from qoqpit.plugin_api import Model, ModelReader

READER = Path(__file__).with_name("model_reader.py").read_text(encoding="utf-8")
NAMED = re.compile(r"\(([\w.:-]*claude-[\w.:-]+(?:\[\w+\])?)\)")
MARK = re.compile(r"\s*(?:\((?:recommended|current|default)\)|[✔✓])\s*$", re.IGNORECASE)
DEFAULT = "default"
UNREADABLE = "Claude Code's answer could not be read"
UNKNOWN = "Claude Code listed its models in a form Qoqpit does not know"


def clean(text: str) -> str:
    """A row's label without its marks: the spacing, "(recommended)" and the tick."""
    cleaned = " ".join(text.split())
    while (shorter := MARK.sub("", cleaned)) != cleaned:
        cleaned = shorter
    return cleaned


def row_model(row: dict[str, object]) -> Model | None:
    value, label, about = row.get("value"), row.get("displayName"), row.get("description")
    if not isinstance(value, str) or not value.strip() or not isinstance(label, str):
        raise ValueError(UNKNOWN)
    if value == DEFAULT:
        return None
    about = about if isinstance(about, str) else ""
    named = NAMED.search(about)
    id = named.group(1) if named else value.strip()
    name, first = clean(label), clean(about.split("·")[0])
    if first.lower().startswith(f"{name.lower()} "):
        name = first
    resolved = row.get("resolvedModel")
    resolved = resolved if isinstance(resolved, str) and resolved not in ("", id) else None
    levels = row.get("supportedEffortLevels")
    efforts = tuple(e for e in levels if isinstance(e, str)) if isinstance(levels, list) else ()
    return Model(id, name or id, resolved, efforts)


def listed(output: bytes) -> tuple[Model, ...]:
    """The picker's rows but its default, once per id, in the picker's order."""
    try:
        rows = json.loads(output)
    except ValueError:
        raise ValueError(UNREADABLE) from None
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise ValueError(UNKNOWN)
    models: dict[str, Model] = {}
    for row in rows:
        if (model := row_model(row)) is not None:
            models.setdefault(model.id, model)
    return tuple(models.values())


MODELS = ModelReader(("python3", "-I", "-c", READER), listed)
