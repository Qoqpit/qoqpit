"""Codex's native question whether to trust a Git folder, answered once on a consented start."""

from pathlib import Path

from qoqpit.plugin_api import WorkspaceDialog

SCOPE = Path(__file__).with_name("workspace_scope.py").read_text(encoding="utf-8")
REVIEW = "Review workspace trust in the Codex terminal."
REASONS = {
    "project": "Project configuration can load permissions, hooks or helpers. " + REVIEW,
    "scope": "Codex may trust a wider workspace. " + REVIEW,
    "unknown": "The workspace scope or configuration could not be verified. " + REVIEW,
}
HEADING = "Folder access"
TRUST = "1. Trust and continue"
BACK = "2. Back to Agent Command Center"
POINTER = "\u203a "
FOOTER = "enter continue · esc back · ^c quit"
QUESTION = (
    "Trust this folder? Codex can read, edit, and run files here, subject to your "
    "permission settings. Folder settings can run code automatically, even "
    "without a model request. Continue only if you trust these files. Your trust "
    "decision will be saved."
)


def selection(lines: list[str], folder: str) -> bool | None:
    """Only recognize the complete native question that names the verified folder alone."""
    match lines:
        case [heading, shown, *body, trust, back, footer] if heading == HEADING and shown == folder:
            if footer == FOOTER and " ".join(body) == QUESTION:
                if (trust, back) == (POINTER + TRUST, BACK):
                    return True
                if (trust, back) == (TRUST, POINTER + BACK):
                    return False
    return None


def folder_question(lines: list[str]) -> bool:
    return lines[:1] == [HEADING]


DIALOG = WorkspaceDialog(folder_question, selection, SCOPE, REASONS, REVIEW)
