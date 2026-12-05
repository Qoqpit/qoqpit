"""Interpret a failed Ona create without retaining its raw output."""

import json
import re
import tempfile
from pathlib import Path

from qoqpit.plugin_api import LifecycleError

STATUS_LINE = re.compile(
    r"^(?:Error:[ \t]*)?"
    r"(failed_precondition|invalid_argument|permission_denied|unauthenticated|"
    r"resource_exhausted|not_found|already_exists):[ \t]*([^\r\n]*)",
    re.MULTILINE | re.IGNORECASE | re.ASCII,
)
LIMIT = re.compile(
    r"(?:maximum(?: number of)? |too many |you've reached your organization's per-user limit for )"
    r"(running|concurrent|total) environments(?: reached)? \(([0-9]{1,6})[ \t]*/[ \t]*"
    r"([0-9]{1,6})\)\.?",
)
POLICY = re.compile(
    r"(?:creat(?:ing|ion of) )?(?:blank|empty|from-scratch) environments? "
    r"(?:is |are )?(?:disabled|forbidden|blocked|not allowed)"
    r"(?: by (?:organization )?policy)?\.?"
)
CLASS = re.compile(
    r"(?:no environment class (?:is )?available|"
    r"environment class (?:is required|not found|is (?:disabled|unavailable)|"
    r"is not available in the requested region))\.?"
)
SOURCE = re.compile(
    r"(?:(?:project|repository) (?:not found|is not accessible)|"
    r"invalid (?:project id|repository url)|repository clone failed)\.?"
)
# Only this fixed vocabulary survives. The remainder may contain credentials or internal URLs.
TRACE = re.compile(
    r"(?:(?:failed to create (?:the )?environment|create environment failed):[ \t]*)?"
    r"((?:failed to|could not|unable to) "
    r"(?:determine|initialize|load|prepare|provision|resolve|select|validate|verify) "
    r"(?:the )?(?:runner configuration|project initializer|repository context|environment class|"
    r"organization policy|runner|project|repository|source))"
    r"(?=$|[.:](?:[ \t]|$)|[ \t]+(?:for|from|on|with)\b)"
)
REASONS = {
    "policy": "Ona policy blocks creating a blank environment.",
    "class": "Ona could not select an environment class. Check the class and region.",
    "source": "Ona could not use the project or repository. Check the source and its access.",
    "permissions": (
        "Ona refused access to create the environment. Check the dedicated account's access."
    ),
    "unknown": "Ona could not create the environment. The refusal did not match a known reason.",
}


def limit_error(kind: str, count: int, limit: int) -> LifecycleError:
    remedy = "Stop an unused environment" if kind == "running" else "Delete an unused environment"
    return LifecycleError(
        f"Ona has {count} of {limit} {kind} environments. {remedy}, then try again.",
        kind=kind,
        count=count,
        limit=limit,
    )


def terminal_status(stderr: str) -> tuple[str | None, str]:
    matches = STATUS_LINE.findall(stderr)
    if len(matches) != 1:
        return None, ""
    ((code, message),) = matches
    return code.lower(), message.strip().lower()


def refusal_category(code: str | None, message: str) -> str:
    if code in {"failed_precondition", "invalid_argument", "permission_denied", "not_found"}:
        for category, pattern in (("policy", POLICY), ("class", CLASS), ("source", SOURCE)):
            if pattern.fullmatch(message):
                return category
    if code in {"permission_denied", "unauthenticated"}:
        return "permissions"
    return "unknown"


def save_diagnostic(data: Path, code: str | None, status: int, message: str) -> str | None:
    trace = TRACE.match(message)
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            dir=data,
            prefix="create-refusal-",
            suffix=".json",
            delete=False,
            encoding="utf-8",
        ) as file:
            json.dump(
                {
                    "operation": "environment.create",
                    "category": "unknown",
                    "providerCode": code,
                    "cliExitStatus": status,
                    **({"trace": trace.group(1)} if trace else {}),
                },
                file,
            )
            file.write("\n")
    except OSError:
        return None
    return f"plugin-data/ona-place/{Path(file.name).name}"


def create_refusal(data: Path, stderr: str, status: int) -> LifecycleError:
    code, message = terminal_status(stderr)
    if code in {"failed_precondition", "resource_exhausted"} and (
        match := LIMIT.fullmatch(message)
    ):
        kind, count, limit = match.groups()
        failure = limit_error("total" if kind == "total" else "running", int(count), int(limit))
        failure.details.update(category="limit", providerCode=code, cliExitStatus=status)
        return failure
    category = refusal_category(code, message)
    failure = LifecycleError(
        REASONS[category], category=category, providerCode=code, cliExitStatus=status
    )
    if category == "unknown" and (path := save_diagnostic(data, code, status, message)):
        failure.details["diagnosticFile"] = path
    return failure
