"""Claude Code's native workspace dialog, for a folder, one with project settings or one inside a
repository or a linked worktree, which a consented launch answers once."""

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
FOOTER = "to confirm"
"""The part of the footer (`Enter to confirm · Esc to cancel`) that marks the dialog's end."""
PLAIN_DIALOG = (
    "Quick safety check: Is this a project you created or one you trust?",
    "(Like your own code, a well-known open source project, or work from your team).",
    "If not, take a moment to review what's in this folder first.",
    "Claude Code'll be able to read, edit, and execute files here.",
    "Security guide",
)
SETTINGS = "Trusting this folder loads .claude/settings.json."
REPOSITORY = (
    "This folder is part of the repository at: {} Saying yes trusts that whole repository, "
    "including anything added there later, and its settings can run commands."
)
REPOSITORY_AT = "part of the repository at: {}"
"""What names the repository the trust then covers, which must be the verified root."""
WARNINGS = (
    "command", "hook", "setting", "mcp", "script", "permission", "secret", "danger", "warning",
    "malicious", "repository", "execute", "network",
)  # fmt: skip
"""Words that, in a sentence the dialog adds, leave the answer to the person."""


def plain(text: str) -> str:
    """The text as compared with the dialog's: Claude Code changes the case and the spacing of
    its words between versions, such as `enter to confirm` for `Enter to confirm`."""
    return " ".join(text.split()).casefold()


def known_body(body: str, folder: str, root: str) -> bool:
    """Whether the dialog's text says nothing about the trust beyond what is known: the
    repository paragraph names the verified root exactly when the trust covers one, and the
    rest is the known text or adds no sentence with a word of warning."""
    if (plain(REPOSITORY_AT.format(root)) in body) != (root != folder):
        return False
    rest = body
    for sentence in (*PLAIN_DIALOG, SETTINGS, REPOSITORY.format(root)):
        rest = rest.replace(plain(sentence), " ")
    return not any(word in rest for word in WARNINGS)


def selection(lines: list[str], folder: str, root: str) -> bool | None:
    """Recognize the native dialog by the parts that matter to the answer, whatever their case
    and spacing: the heading, the verified path, the two choices, the footer and the paragraph
    naming the repository, the main one for a linked worktree, that the trust then covers. A
    sentence it adds with a word of warning leaves the answer to the person."""
    yes_text = plain(YES if root == folder else YES_REPOSITORY)
    no_text, pointer = plain(NO), plain(POINTER)
    match lines:
        case [_, heading, shown, *body, no, yes, footer] if (
            plain(heading) == plain(HEADING) and shown == folder and FOOTER in plain(footer)
        ):
            if not known_body(plain(" ".join(body)), folder, root):
                return None
            choices = (plain(no), plain(yes))
            if choices == (f"{pointer} {no_text}", yes_text):
                return False
            if choices == (no_text, f"{pointer} {yes_text}"):
                return True
    return None


def workspace_dialog(lines: list[str]) -> bool:
    match lines:
        case [rule, heading, *_] if plain(heading) == plain(HEADING) and set(rule) == {"─"}:
            return True
    return False


DIALOG = WorkspaceDialog(workspace_dialog, selection, SCOPE, REASONS, REVIEW, move=b"\x1b[B")
