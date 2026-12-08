"""What Tasks needs, for the set-up checklist: the repositories named in its settings and
the GitHub CLI that reads their issues, found on the `PATH` without running it, and the
outcome of its last reading. Checking reads nothing from GitHub."""

from collections.abc import Sequence

from qoqpit.plugin_api import SetupButton, SetupLine, find_program

from .queue import TaskQueue

GH_HELP = "https://cli.github.com"


class TasksSetup:
    id = "tasks"

    def __init__(self, queue: TaskQueue) -> None:
        self.queue = queue

    async def lines(self) -> Sequence[SetupLine]:
        named = len(self.queue.defaults().folders)
        line = SetupLine(
            id="tasks.github",
            title="GitHub issues for Tasks",
            state="ready",
            reason=f"Reads the issues assigned to you in {plural(named)} with gh.",
            button=SetupButton(label="Open Tasks settings", page="tasks"),
        )
        gh = await find_program("gh")
        errors = sorted(set(self.queue.errors.values()))
        update: dict[str, object]
        if not named:
            update = {
                "state": "missing",
                "reason": "No GitHub repository is named, so Tasks reads nothing.",
                "todo": "Name the repositories in the settings of Tasks.",
            }
        elif gh is None or gh.problem is not None:
            update = {
                "state": "broken",
                "reason": gh.problem if gh else "The GitHub CLI (gh) is not on the PATH.",
                "todo": "Install the GitHub CLI and sign it in with gh auth login.",
                "button": SetupButton(label="Open the guide", url=GH_HELP),
            }
        elif errors:
            update = {
                "state": "broken",
                "reason": "The last reading failed: " + " ".join(errors),
                "todo": "Check the sign-in of gh and its access to the repositories.",
            }
        elif not self.queue.loaded:
            update = {"state": "unknown", "reason": "Not read from GitHub yet."}
        else:
            update = {"button": None}
        return [line.model_copy(update=update)]


def plural(count: int) -> str:
    return "1 repository" if count == 1 else f"{count} repositories"
