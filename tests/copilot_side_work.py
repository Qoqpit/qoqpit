"""What Copilot logs of a compaction and of work in the background, as the Copilot tests'
driver plays the side steps (`qoqpit.testing.side_work_steps`): a compaction's start and
end, a shell in `async` mode and Copilot's note that it completed, and a subagent's call and
end, which Copilot is not known to note in the background."""

from typing import Protocol

from qoqpit.kernel.harnesses import Usage
from qoqpit.testing.fake_harness import Step
from qoqpit.testing.side_work_steps import (
    BeginsCompacting,
    Compacts,
    EndsInBackground,
    StartsInBackground,
)

TRIGGERS = {"auto": "threshold", "manual": "user"}
STARTED = "<command started in background with shellId: 7>"


class Logging(Protocol):
    background: dict[str, str]
    """The description of each shell in the background by its call; a subagent's is empty."""

    def write(self, kind: str, data: dict[str, object]) -> None: ...

    def usage(self, usage: Usage) -> None: ...


def side(driver: Logging, step: Step) -> None:
    match step:
        case BeginsCompacting(trigger):
            driver.write("session.compaction_start", {"trigger": TRIGGERS[trigger]})
        case Compacts(before, after):
            done: dict[str, object] = {"preCompactionTokens": before, "postCompactionTokens": after}
            driver.write("session.compaction_complete", done | {"success": True})
        case StartsInBackground(kind, label, call, usage):
            described = f"Run {label}"
            given = {"command": label, "description": described, "mode": "async"}
            tool = "bash" if kind == "command" else "task"
            request = {"toolCallId": call, "name": tool, "arguments": given}
            driver.usage(usage)
            driver.write("assistant.message", {"messageId": usage.reply, "toolRequests": [request]})
            result: dict[str, object] = {"toolCallId": call, "result": {"content": STARTED}}
            driver.write("tool.execution_complete", result)
            driver.background[call] = described if kind == "command" else ""
        case EndsInBackground(call) if not driver.background[call]:
            driver.write("subagent.completed", {"toolCallId": call})
        case EndsInBackground(call):
            ended = {"type": "shell_completed", "description": driver.background[call]}
            driver.write("system.notification", {"kind": ended | {"exitCode": 0}})
