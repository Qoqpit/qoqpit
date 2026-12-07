"""Codex's native questions at start, answered once each on a consented start: whether to trust a
Git folder or the repository it is in, and its review of the hooks that are new or changed."""

import re
from pathlib import Path

from qoqpit.plugin_api import WorkspaceDialog

SCOPE = Path(__file__).with_name("workspace_scope.py").read_text(encoding="utf-8")
REVIEW = "Review workspace trust in the Codex terminal."
REASONS = {
    "scope": "Codex may trust a wider workspace. " + REVIEW,
    "unknown": "The workspace scope or configuration could not be verified. " + REVIEW,
}
HEADING = "Folder access"
TRUST = "1. Trust and continue"
BACK = "2. Back to Agent Command Center"
POINTER = "\u203a "
FOOTER = "enter continue · esc back · ^c quit"
SUBFOLDER = (
    "Note: You\u2019re in a subdirectory of a Git project. Trusting will apply to the "
    "repository root:"
)
QUESTION = (
    "Trust this folder? Codex can read, edit, and run files here, subject to your "
    "permission settings. Folder settings can run code automatically, even "
    "without a model request. Continue only if you trust these files. Your trust "
    "decision will be saved."
)
HOOKS_REVIEW = "Review hooks in the Codex terminal."
HOOKS_REASONS = {
    "scope": "Codex may trust a wider workspace. " + HOOKS_REVIEW,
    "unknown": HOOKS_REVIEW,
}
HOOKS_HEADING = "Hooks need review"
HOOKS_COUNT = re.compile(r"1 hook is new or changed\.|[1-9]\d* hooks are new or changed\.")
HOOKS_NOTE = "Hooks can run outside the sandbox after you trust them."
HOOKS_CHOICES = (
    "1. Review hooks",
    "2. Trust all and continue",
    "3. Continue without trusting (hooks won't run)",
)
HOOKS_FOOTER = "enter confirm · esc skip"


def selection(lines: list[str], folder: str, root: str) -> bool | None:
    """Only recognize the complete native question about the verified folder, with Codex's note
    naming the verified repository root when the trust is kept there, for a folder below it or a
    linked worktree, whose root is the main repository's."""
    note = [] if root == folder else [SUBFOLDER, root]
    match lines:
        case [heading, shown, *body, trust, back, footer] if heading == HEADING and shown == folder:
            if footer == FOOTER and " ".join(body) == " ".join([*note, QUESTION]):
                if (trust, back) == (POINTER + TRUST, BACK):
                    return True
                if (trust, back) == (TRUST, POINTER + BACK):
                    return False
    return None


def folder_question(lines: list[str]) -> bool:
    return lines[:1] == [HEADING]


def marked(chosen: int) -> list[str]:
    return [(POINTER if at == chosen else "") + text for at, text in enumerate(HOOKS_CHOICES)]


def hooks_selection(lines: list[str], _folder: str, _root: str) -> bool | None:
    """Only recognize the complete review with `Trust all and continue` or `Review hooks`
    selected; the folder decides nothing, since Codex keeps hook trust for the account."""
    match lines:
        case [heading, count, note, *choices, footer] if heading == HOOKS_HEADING:
            if (note, footer) == (HOOKS_NOTE, HOOKS_FOOTER) and HOOKS_COUNT.fullmatch(count):
                if choices == marked(1):
                    return True
                if choices == marked(0):
                    return False
    return None


def hooks_review(lines: list[str]) -> bool:
    return lines[:1] == [HOOKS_HEADING]


def asked(lines: list[str]) -> bool:
    return folder_question(lines) or hooks_review(lines)


def unanswered(lines: list[str], kept: str | None, *, ready: bool) -> str | None:
    """What the person is told about a question still on the screen that nobody answers: the
    reason already given while it shows, else the hooks review's; nothing once the message box
    is back, even below a question still drawn above it."""
    if ready or (lines and not asked(lines)):
        return None
    return kept or (HOOKS_REVIEW if hooks_review(lines) else None)


DIALOG = WorkspaceDialog(folder_question, selection, SCOPE, REASONS, REVIEW)
HOOKS = WorkspaceDialog(
    hooks_review, hooks_selection, SCOPE, HOOKS_REASONS, HOOKS_REVIEW, move=b"\x1b[B"
)
DIALOGS = (DIALOG, HOOKS)
