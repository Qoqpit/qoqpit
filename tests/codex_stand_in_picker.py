"""The `/model` picker of the Codex stand-in, drawn in Codex 0.174.0's words: the listed models
of `fixtures/codex/models.json`, then the chosen model's reasoning levels, with Max and Ultra
behind `More reasoning…`. Up and Down move the mark and wrap, Esc goes back a step. `s` on a
level keeps the model and the level for this session only; Enter there saves them as the
default in `config.toml`, as Codex does. With `QOQPIT_FIXTURE_NO_SESSION_KEY` the levels offer
no `s`, as an older Codex."""

import json
import os
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

TITLES = ("Select Model and Effort", "Select Reasoning Level for {}", "Advanced Reasoning")
WORDS = {
    "low": "Low",
    "medium": "Medium",
    "high": "High",
    "xhigh": "Extra high",
    "max": "Max",
    "ultra": "Ultra",
}
MORE = "More reasoning…"
ADVANCED = ("max", "ultra")


@dataclass(frozen=True)
class Listed:
    slug: str
    name: str
    efforts: tuple[str, ...]
    default: str | None


def listed(path: Path) -> list[Listed]:
    models: dict[str, Listed] = {}
    for model in json.loads(path.read_text())["models"]:
        if model.get("visibility") == "list":
            levels = tuple(level["effort"] for level in model.get("supported_reasoning_levels", []))
            name = " ".join(model["display_name"].split())
            default = model.get("default_reasoning_level")
            models.setdefault(model["slug"], Listed(model["slug"], name, levels, default))
    return list(models.values())


@dataclass
class Picker:
    models: list[Listed]
    model: str
    effort: str
    step: int = 0
    mark: int = 0
    chosen: Listed | None = None
    rows: list[str] = field(default_factory=list)

    def open(self) -> list[str]:
        self.step, self.chosen = 0, None
        self.rows = [model.slug for model in self.models]
        self.mark = next((i for i, slug in enumerate(self.rows) if slug == self.model), 0)
        return self.screen()

    def levels(self, *, advanced: bool) -> list[str]:
        assert self.chosen is not None
        efforts = self.chosen.efforts
        if advanced:
            self.step, self.rows = 2, [effort for effort in efforts if effort in ADVANCED]
        else:
            self.step = 1
            self.rows = [effort for effort in efforts if effort not in ADVANCED]
            self.rows += [MORE] if any(effort in ADVANCED for effort in efforts) else []
        current = self.effort if self.chosen.slug == self.model else self.chosen.default
        self.mark = next((i for i, row in enumerate(self.rows) if row == current), 0)
        return self.screen()

    def label(self, row: str) -> str:
        if self.step == 0:
            model = next(model for model in self.models if model.slug == row)
            return model.name + (" (current)" if row == self.model else "")
        if row == MORE:
            return row
        assert self.chosen is not None
        marks = " (default)" if row == self.chosen.default else ""
        current = self.chosen.slug == self.model and row == self.effort
        return WORDS[row] + marks + (" (current)" if current else "")

    def screen(self) -> list[str]:
        assert self.step == 0 or self.chosen is not None
        title = TITLES[self.step].format(self.chosen.name if self.chosen else "")
        width = max(len(self.label(row)) for row in self.rows) + 2
        shown = []
        for index, row in enumerate(self.rows, 1):
            text = f"{index}. {self.label(row).ljust(width)}"
            about = "Max and Ultra consume usage limits faster" if row == MORE else "About it"
            if index - 1 == self.mark:
                shown.append(f"\x1b[1;7m\u203a {text}\x1b[0;7m{about}\x1b[0m")
            else:
                shown.append(f"  {text}\x1b[2m{about}\x1b[0m")
        on_level = self.step > 0 and self.rows[self.mark] != MORE
        key = "enter select" if not on_level else "enter default · s session"
        if on_level and os.environ.get("QOQPIT_FIXTURE_NO_SESSION_KEY"):
            key = "enter default"
        warning = ["  ⚠ Consumes usage limits faster"] if self.step == 2 else []
        return ["\x1b[2J\x1b[H  " + title, *warning, *shown, f"  {key} · esc back"]

    def press(self, key: str) -> tuple[list[str] | None, tuple[str, str, bool] | None]:
        """The screen after `key`, None once the picker closed, and a choice it made:
        (model, effort, for this session only)."""
        if key in ("up", "down"):
            self.mark = (self.mark + (1 if key == "down" else -1)) % len(self.rows)
            return self.screen(), None
        if key == "escape":
            if self.step == 0:
                return None, None
            if self.step == 2:
                return self.levels(advanced=False), None
            return self.open(), None
        if key == "enter" and self.step == 0:
            self.chosen = self.models[self.mark]
            return self.levels(advanced=False), None
        return self.level(key)

    def level(self, key: str) -> tuple[list[str] | None, tuple[str, str, bool] | None]:
        row = self.rows[self.mark]
        if key == "enter" and row == MORE:
            return self.levels(advanced=True), None
        if self.step > 0 and row != MORE and key in ("enter", "s"):
            session = key == "s"
            if session and os.environ.get("QOQPIT_FIXTURE_NO_SESSION_KEY"):
                return self.screen(), None
            assert self.chosen is not None
            return None, (self.chosen.slug, row, session)
        return self.screen(), None


def save_default(home: Path, model: str, effort: str) -> None:
    """Keep the choice as Codex keeps a default: the top keys of `config.toml`."""
    config = home / "config.toml"
    text = config.read_text() if config.exists() else ""
    text = re.sub(r"(?m)^(model|model_reasoning_effort) = .*\n", "", text)
    tomllib.loads(text)
    config.write_text(f'model = "{model}"\nmodel_reasoning_effort = "{effort}"\n{text}')
