"""The questions the Codex stand-in asks before its message box, in Codex 0.174.0's words: whether
to trust a Git folder, naming the repository's root (the main one for a linked worktree) for a
folder whose trust it keeps there, in other words with `QOQPIT_FIXTURE_TRUST_VARIANT`, and with
`QOQPIT_FIXTURE_HOOKS_REVIEW` the review of its hooks. Keys typed into them are kept in
`$CODEX_HOME/fixture-keys`."""

import json
import os
import sys
import tomllib
import tty
from collections.abc import Iterator
from pathlib import Path

HOME = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")


def show(*lines: str) -> None:
    sys.stdout.write("\r\n".join(lines) + "\r\n")
    sys.stdout.flush()


TRUST_QUESTION = (
    "  Trust this folder? Codex can read, edit, and run files here, subject to your",
    "  permission settings. Folder settings can run code automatically, even",
    "  without a model request. Continue only if you trust these files. Your trust",
    "  decision will be saved.",
)
TRUST_CHOICES = ("1. Trust and continue", "2. Back to Agent Command Center")
HOOKS_REVIEW = (
    "  Hooks need review",
    "  2 hooks are new or changed.",
    "  Hooks can run outside the sandbox after you trust them.",
)
HOOKS_VARIANT = (
    "  Hooks need review",
    "  2 hooks may run commands outside the sandbox.",
    "  Hooks can run outside the sandbox after you trust them.",
)
HOOKS_CHOICES = (
    "1. Review hooks",
    "2. Trust all and continue",
    "3. Continue without trusting (hooks won't run)",
)
HOOKS = ("post_tool_use", "user_prompt_submit")


def main_root(path: Path) -> Path:
    """The repository's root for a folder holding `.git`, the main one's for a linked worktree,
    and the folder itself for another Git link, such as a submodule's."""
    git = path / ".git"
    if git.is_dir():
        return path
    gitdir = (path / git.read_text().removeprefix("gitdir: ").strip()).resolve()
    common = gitdir / "commondir"
    return (gitdir / common.read_text().strip()).resolve().parent if common.exists() else path


def repository(folder: Path) -> Path | None:
    found = next((path for path in (folder, *folder.parents) if (path / ".git").exists()), None)
    return None if found is None else main_root(found)


def trusted(root: Path) -> bool:
    config = HOME / "config.toml"
    settings = tomllib.loads(config.read_text()) if config.exists() else {}
    level: object = settings.get("projects", {}).get(str(root), {}).get("trust_level")
    return level == "trusted"


def hooks_trusted() -> bool:
    config = HOME / "config.toml"
    settings = tomllib.loads(config.read_text()) if config.exists() else {}
    state: dict[str, object] = settings.get("hooks", {}).get("state", {})
    return all(f"{HOME / 'hooks.json'}:{event}:0:0" in state for event in HOOKS)


def kept_keys() -> Iterator[bytes]:
    while keys := os.read(0, 32):
        with (HOME / "fixture-keys").open("ab") as file:
            file.write(keys)
        yield keys


def ask_trust(folder: Path, root: Path) -> bool:
    note = (
        "  Note: You\u2019re in a subdirectory of a Git project. Trusting will apply to the",
        "  repository root:",
        f"  {root}",
    )
    tty.setraw(0)
    variant = os.environ.get("QOQPIT_FIXTURE_TRUST_VARIANT")
    chosen = 0
    while True:
        choices = [
            ("\x1b[1;7m\u203a " if at == chosen else "\x1b[0m  ") + text
            for at, text in enumerate(TRUST_CHOICES)
        ]
        show(
            "\x1b[2J\x1b[H  Folder access",
            f"  {folder}",
            *(note if root != folder else ()),
            *(("  Folder settings changed since you last trusted it.",) if variant else ()),
            *TRUST_QUESTION,
            *choices,
            "  enter continue · esc back · ^c quit",
        )
        keys = next(kept_keys(), b"")
        if keys in (b"\x1b[A", b"\x1b[B"):
            chosen = int(keys == b"\x1b[B")
        elif keys == b"\r" and chosen == 0:
            with (HOME / "config.toml").open("a", encoding="utf-8") as config:
                config.write(f'\n[projects.{json.dumps(str(root))}]\ntrust_level = "trusted"\n')
            return True
        elif keys in (b"", b"\r", b"\x1b"):
            return False


def review_hooks() -> bool:
    """Codex's review of hooks it does not trust yet; Enter on `Trust all` keeps their trust."""
    if hooks_trusted():
        return True
    tty.setraw(0)
    variant = os.environ["QOQPIT_FIXTURE_HOOKS_REVIEW"] == "variant"
    review = HOOKS_VARIANT if variant else HOOKS_REVIEW
    chosen = 0
    while True:
        choices = [
            ("\x1b[1;7m\u203a " if at == chosen else "\x1b[0m  ") + text
            for at, text in enumerate(HOOKS_CHOICES)
        ]
        show("\x1b[2J\x1b[H" + review[0], *review[1:], *choices, "  enter confirm · esc skip")
        keys = next(kept_keys(), b"")
        if keys in (b"\x1b[A", b"\x1b[B"):
            step = 1 if keys == b"\x1b[B" else -1
            chosen = max(0, min(len(HOOKS_CHOICES) - 1, chosen + step))
        elif keys == b"2":
            chosen = 1
        elif keys == b"\r" and chosen == 1:
            with (HOME / "config.toml").open("a", encoding="utf-8") as config:
                for event in HOOKS:
                    key = json.dumps(f"{HOME / 'hooks.json'}:{event}:0:0")
                    config.write(f'\n[hooks.state.{key}]\ntrusted_hash = "sha256:fixture"\n')
            return True
        elif keys in (b"3", b"\x1b") or (keys == b"\r" and chosen == 2):
            return True
        elif not keys:
            return False


def answered(folder: Path) -> bool:
    """Ask what Codex asks before its message box; whether the person let it go on."""
    root = repository(folder)
    if root is not None and not trusted(root) and not ask_trust(folder, root):
        return False
    return not os.environ.get("QOQPIT_FIXTURE_HOOKS_REVIEW") or review_hooks()
