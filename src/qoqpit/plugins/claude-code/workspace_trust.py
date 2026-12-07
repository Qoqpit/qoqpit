"""Claude Code's ordinary native workspace dialog, which a consented launch answers once."""

from pathlib import Path

from qoqpit.plugin_api import WorkspaceDialog

SCOPE = Path(__file__).with_name("workspace_scope.py").read_text(encoding="utf-8")
REVIEW = "Review workspace trust in the Claude Code terminal."
REASONS = {
    "project": "Project configuration can load permissions, hooks or helpers. " + REVIEW,
    "scope": "Claude Code may trust a wider workspace. " + REVIEW,
    "unknown": "The workspace scope or configuration could not be verified. " + REVIEW,
}
NO = "No, exit"
YES = "Yes, I trust this folder"
POINTER = "\u276f "
HEADING = "Accessing workspace:"
FOOTER = "Enter to confirm · Esc to cancel"
PLAIN_DIALOG = (
    "Quick safety check: Is this a project you created or one you trust? "
    "(Like your own code, a well-known open source project, or work from your team). "
    "If not, take a moment to review what's in this folder first. "
    "Claude Code'll be able to read, edit, and execute files here. Security guide"
)


def selection(lines: list[str], folder: str) -> bool | None:
    """Only recognize the complete native dialog that contains the verified path."""
    match lines:
        case [_, _, shown, *body, no, yes, footer] if shown == folder and footer == FOOTER:
            if " ".join(body) == PLAIN_DIALOG:
                if (no, yes) == (POINTER + NO, YES):
                    return False
                if (no, yes) == (NO, POINTER + YES):
                    return True
    return None


def workspace_dialog(lines: list[str]) -> bool:
    match lines:
        case [rule, heading, *_] if heading == HEADING and set(rule) == {"─"}:
            return True
    return False


DIALOG = WorkspaceDialog(workspace_dialog, selection, SCOPE, REASONS, REVIEW, move=b"\x1b[B")
