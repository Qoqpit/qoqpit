"""How a Codex session starts with its model, reasoning effort, permission mode and
auto-compact limit: `--model`, `-c model_reasoning_effort=...`, the sandbox and approval
options of the Codex app's presets, as the Ona cockpit names them, Full access, Codex's own
Full Access preset, unless another is picked, and `-c model_auto_compact_token_limit=...`.
Each applies to that session only; `config.toml` is left as it is. A session whose limit
nobody names starts at 350k, the Ona cockpit's. Codex compacts at nine tenths of its window
where that comes first, so 1m is its own limit."""

import runpy
from collections.abc import Sequence
from pathlib import Path

from qoqpit.plugin_api import LaunchRequest, Model, PermissionMode, Place, Start, StartChoices

EFFORTS = tuple(runpy.run_path(str(Path(__file__).with_name("picker.py")))["EFFORTS"])
MODES = (
    PermissionMode("read-only", "Read only", "Reads files; asks before changing anything."),
    PermissionMode("auto", "Auto", "Edits files in the folder; asks to go beyond it."),
    PermissionMode(
        "full-access",
        "Full access",
        "Acts without asking you, across the computer and the network.",
        unattended=True,
    ),
    PermissionMode(
        "never-ask", "Never ask", "Acts without asking you, in the folder.", unattended=True
    ),
    PermissionMode(
        "bypass", "Bypass", "Acts without asking you, with no sandbox.", unattended=True
    ),
)
COMPACT = (*(f"{size}k" for size in range(100, 501, 50)), "1m")
ASKS = ("--ask-for-approval", "on-request")
NEVER_ASKS = ("--ask-for-approval", "never")
WORDS = {
    "read-only": ("--sandbox", "read-only", *ASKS),
    "auto": ("--sandbox", "workspace-write", *ASKS),
    "full-access": ("--sandbox", "danger-full-access", *NEVER_ASKS),
    "never-ask": ("--sandbox", "workspace-write", *NEVER_ASKS),
    "bypass": ("--dangerously-bypass-approvals-and-sandbox",),
}


def options(start: Start) -> list[str]:
    words = []
    if start.model is not None:
        words += ["--model", start.model]
    if start.effort is not None:
        words += ["-c", f'model_reasoning_effort="{start.effort}"']
    if start.permission_mode is not None:
        words += WORDS[start.permission_mode]
    if start.compact is not None:
        tokens = int(start.compact[:-1]) * (1_000_000 if start.compact.endswith("m") else 1_000)
        words += ["-c", f"model_auto_compact_token_limit={tokens}"]
    return words


START = StartChoices(
    "codex",
    options,
    EFFORTS,
    MODES,
    COMPACT,
    permission_default="full-access",
    compact_default="350k",
)


def checked(request: LaunchRequest, catalog: Sequence[Model]) -> list[str]:
    """The start options for a request, once Codex is known to offer its model."""
    if request.source is None and request.model not in {None, *(model.id for model in catalog)}:
        raise ValueError(f"Codex offers no model {request.model!r}")
    return list(START.options(Start.of(request)))


REFERENCE = "Your reference material is in {}; read files there when you need them."


async def instructions(request: LaunchRequest, place: Place) -> str:
    """The text a launch adds to Codex's own instructions: the kind's, and where its reference
    material is when the kind has some."""
    text = request.instructions or ""
    reference = f"{request.kind_folder}/reference"
    if request.kind_folder and not (await place.run(["test", "-d", reference], 10)).exit_code:
        text += "\n\n" + REFERENCE.format(reference)
    return text.strip()
