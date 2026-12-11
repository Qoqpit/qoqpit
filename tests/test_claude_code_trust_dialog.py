"""Which wordings of Claude Code's workspace dialog a consented launch answers."""

import pytest

from tests.claude_code import load

TRUST = load("workspace_trust")
RULE = "─" * 24
FOLDER, REPO = "/work/new", "/work"
BODY = [
    "Quick safety check: Is this a project you created or one you trust?",
    "(Like your own code, a well-known open source project, or work from your team).",
    "If not, take a moment to review what's in this folder first.",
    "Claude Code'll be able to read, edit, and execute files here.",
    "Security guide",
]
REPOSITORY = [
    "This folder is part of the repository at:",
    REPO,
    "Saying yes trusts that whole repository, including anything added there",
    "later, and its settings can run commands.",
]


def dialog(body: list[str], yes: str = "Yes, I trust this folder", footer: str = "") -> list[str]:
    return [
        RULE,
        "Accessing workspace:",
        FOLDER,
        *body,
        "No, exit",
        f"\u276f {yes}",
        footer or "Enter to confirm · Esc to cancel",
    ]


@pytest.mark.parametrize(
    "lines",
    [
        dialog(BODY),
        dialog(BODY, footer="enter to confirm · esc to cancel"),
        [line.upper() if line != FOLDER else line for line in dialog(BODY)],
        dialog([*BODY[:3], "Have a nice day."]),
    ],
    ids=["as-known", "lower-footer", "upper-case", "harmless-sentence"],
)
def test_a_differently_worded_dialog_for_the_folder_is_answered(lines: list[str]) -> None:
    assert TRUST.selection(lines, FOLDER, FOLDER) is True


@pytest.mark.parametrize(
    ("lines", "root"),
    [
        (dialog([*BODY, "This folder has hooks that run when Claude Code starts."]), FOLDER),
        (dialog([*BODY, "Its MCP servers will start."]), FOLDER),
        (dialog([*BODY, *REPOSITORY]), FOLDER),
        (dialog(BODY, "Yes, I trust this folder and its repository"), REPO),
        (dialog([*BODY, *REPOSITORY[:1], "/elsewhere", *REPOSITORY[2:]]), REPO),
    ],
    ids=["hooks", "mcp", "unexpected-repository", "repository-not-named", "other-repository"],
)
def test_a_dialog_that_says_more_about_the_trust_is_left_to_the_person(
    lines: list[str], root: str
) -> None:
    assert TRUST.selection(lines, FOLDER, root) is None


def test_the_repository_dialog_naming_the_verified_root_is_answered() -> None:
    lines = dialog([*BODY, *REPOSITORY], "Yes, I trust this folder and its repository")
    assert TRUST.selection(lines, FOLDER, REPO) is True
