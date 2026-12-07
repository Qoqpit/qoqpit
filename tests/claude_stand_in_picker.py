"""The `/model` picker of the Claude Code stand-in, drawn as Claude Code's: the rows its print
mode lists, the arrow on the model in use, and under them the effort, which ←/→ moves within
the levels the row takes. `s` keeps the arrow's model and the effort for this session only,
after "Switch model?" for another model; Enter saves them as the default in `settings.json`,
as Claude Code does. With `QOQPIT_FIXTURE_NO_SESSION_KEY` the picker offers no `s`, as an older
Claude Code. What it did is said as Claude Code says it in the transcript."""

import json
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

EFFORTS = ("low", "medium", "high", "xhigh", "max")
NAMED = re.compile(r"\(([\w.:-]*claude-[\w.:-]+(?:\[\w+\])?)\)")
KEYS = {b"\x1b[A": "up", b"\x1b[B": "down", b"\x1b[C": "right", b"\x1b[D": "left"}
KEYS |= {b"\x1b": "escape", b"\r": "enter", b"s": "s"}


def keys(chunk: bytes) -> list[str]:
    found = []
    while chunk:
        key = next((key for key in KEYS if len(key) > 1 and chunk.startswith(key)), chunk[:1])
        found.append(KEYS.get(key, "other"))
        chunk = chunk[len(key) :]
    return found


def row_id(row: dict[str, Any]) -> str:
    named = NAMED.search(str(row.get("description", "")))
    return named.group(1) if named else str(row["value"])


def row_name(row: dict[str, Any]) -> str:
    return str(row["displayName"]).replace(" (recommended)", "")


@dataclass
class Picker:
    rows: list[dict[str, Any]]
    model: str
    effort: str
    mark: int = 0
    wanted: str = ""
    asking: bool = False

    def open(self) -> list[str]:
        self.mark = next((i for i, row in enumerate(self.rows) if row_id(row) == self.model), 0)
        self.wanted, self.asking = self.effort, False
        return self.screen()

    def efforts(self) -> list[str]:
        levels = self.rows[self.mark].get("supportedEffortLevels")
        return list(levels) if isinstance(levels, list) else list(EFFORTS)

    def screen(self) -> list[str]:
        if self.asking:
            name = row_name(self.rows[self.mark])
            return [
                "\x1b[2J\x1b[H Switch model?",
                " Switching mid-conversation re-reads the conversation without its cache.",
                f" \u276f 1. Yes, switch to {name}",
                "   2. No, go back",
                " Enter to confirm · Esc to cancel",
            ]
        shown = ["\x1b[2J\x1b[H  Select model", "  Your pick is the default for new sessions."]
        width = max(len(row_name(row)) for row in self.rows) + 4
        for index, row in enumerate(self.rows):
            label = row_name(row) + (" ✔" if row_id(row) == self.model else "")
            arrow = "\u276f" if index == self.mark else " "
            shown.append(f"  {arrow} {index + 1}. {label.ljust(width)}{row.get('description', '')}")
        session = " s to use this session only ·"
        session = "" if os.environ.get("QOQPIT_FIXTURE_NO_SESSION_KEY") else session
        word = self.wanted if self.wanted in self.efforts() else self.efforts()[-1]
        return [
            *shown,
            f"  ◐ {word.capitalize()} effort ←/→ to adjust",
            f"  ↑/↓ to navigate ·{session} Enter to save · Esc to cancel",
        ]

    def press(self, key: str) -> tuple[list[str] | None, tuple[str, str, bool] | None]:
        """The screen after `key`, None once the picker closed, and a choice it made:
        (the row's id, the effort, for this session only)."""
        efforts = self.efforts()
        if self.asking:
            if key == "enter":
                return None, (row_id(self.rows[self.mark]), self.wanted, True)
            self.asking = key != "escape"
            return self.screen(), None
        if key in ("up", "down"):
            self.mark = (self.mark + (1 if key == "down" else -1)) % len(self.rows)
        elif key in ("left", "right"):
            at = efforts.index(self.wanted) if self.wanted in efforts else len(efforts) - 1
            at = max(0, min(len(efforts) - 1, at + (1 if key == "right" else -1)))
            self.wanted = efforts[at]
        elif key == "escape":
            return None, None
        elif key == "enter":
            return None, (row_id(self.rows[self.mark]), self.wanted, False)
        elif key == "s" and not os.environ.get("QOQPIT_FIXTURE_NO_SESSION_KEY"):
            if row_id(self.rows[self.mark]) == self.model:
                return None, (self.model, self.wanted, True)
            self.asking = True
        return self.screen(), None

    def said(self, model: str, effort: str, *, session: bool) -> str:
        """What Claude Code writes to the transcript for the choice, as Claude Code 2.1.339
        does: the default row by the model it stands for, the effort only when it changed."""
        row = next(row for row in self.rows if row_id(row) == model)
        stands = re.search(r"\(currently (.+?)\)", str(row.get("description", "")))
        name = f"{stands[1]} (default)" if row["value"] == "default" and stands else row_name(row)
        if (model, effort) == (self.model, self.effort):
            return f"Kept model as `{name}`"
        kept = "for this session only" if session else "and saved as your default for new sessions"
        effort_said = f" with `{effort}` effort" if effort != self.effort else ""
        return f"Set model to `{name}` {kept}{effort_said}"


def save_default(settings: Path, model: str, effort: str) -> None:
    """Keep the choice as Claude Code keeps a default: in `settings.json`."""
    kept = json.loads(settings.read_text()) if settings.exists() else {}
    settings.write_text(json.dumps(kept | {"model": model, "effortLevel": effort}, indent=2))


def keep_window(settings: Path, model: str, size: str) -> None:
    """Keep the auto-compact window under the model, in tokens, as Claude Code 2.1.339 does:
    `modelSettings` by the model's id without `[1m]`."""
    kept = json.loads(settings.read_text()) if settings.exists() else {}
    tokens = int(float(size[:-1]) * (1_000_000 if size.endswith("m") else 1000))
    by_model = kept.setdefault("modelSettings", {}).setdefault(model.removesuffix("[1m]"), {})
    by_model["autoCompactWindow"] = tokens
    settings.write_text(json.dumps(kept, indent=2))
