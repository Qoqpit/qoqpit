"""Claude Code's native workspace dialog, for a folder, one with project settings or one inside a
repository, which a consented launch answers once."""

from pathlib import Path

from qoqpit.plugin_api import WorkspaceDialog

SCOPE = Path(__file__).with_name("workspace_scope.py").read_text(encoding="utf-8")
REVIEW = "Review workspace trust in the Claude Code terminal."
REASONS = {
    "scope": "Claude Code may trust a wider workspace. " + REVIEW,
    "unknown": "The workspace scope or configuration could not be verified. " + REVIEW,
}
NO = "No, exit"
YES = "Yes, I trust this folder"
YES_REPOSITORY = "Yes, I trust this folder and its repository"
POINTER = "\u276f "
HEADING = "Accessing workspace:"
FOOTER = "Enter to confirm · Esc to cancel"
PLAIN_DIALOG = (
    "Quick safety check: Is this a project you created or one you trust? "
    "(Like your own code, a well-known open source project, or work from your team). "
    "If not, take a moment to review what's in this folder first. "
    "Claude Code'll be able to read, edit, and execute files here. Security guide"
)


SETTINGS = "Trusting this folder loads .claude/settings.json."
REPOSITORY = (
    "This folder is part of the repository at: {} Saying yes trusts that whole repository, "
    "including anything added there later, and its settings can run commands."
)


def selection(lines: list[str], folder: str, root: str) -> bool | None:
    """Only recognize the complete native dialog that contains the verified path, as Claude Code
    shows it for a folder, for one with project settings, or for one inside a repository."""
    bodies: tuple[str, ...]
    if root == folder:
        warned = PLAIN_DIALOG.removesuffix(" Security guide")
        bodies, yes_text = (PLAIN_DIALOG, f"{warned} {SETTINGS} Security guide"), YES
    else:
        bodies, yes_text = (f"{PLAIN_DIALOG} {REPOSITORY.format(root)}",), YES_REPOSITORY
    match lines:
        case [_, _, shown, *body, no, yes, footer] if shown == folder and footer == FOOTER:
            if " ".join(body) in bodies:
                if (no, yes) == (POINTER + NO, yes_text):
                    return False
                if (no, yes) == (NO, POINTER + yes_text):
                    return True
    return None


def workspace_dialog(lines: list[str]) -> bool:
    match lines:
        case [rule, heading, *_] if heading == HEADING and set(rule) == {"─"}:
            return True
    return False


DIALOG = WorkspaceDialog(workspace_dialog, selection, SCOPE, REASONS, REVIEW, move=b"\x1b[B")
