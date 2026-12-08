"""The Tasks sidebar, settings and public methods."""

from qoqpit.plugin_api import SETUP, NoParams, Plugin, Setting

from .queue import Settings, TaskQueue
from .records import ListTasks, StartTask, Task, TaskList, TaskRef, configuration_error
from .setup_line import TasksSetup


async def setup(plugin: Plugin) -> None:
    repositories = plugin.setting(
        Setting(
            name="repositories",
            value_type=str,
            default="",
            label="GitHub repositories",
            description="Comma-separated owner/name entries. "
            "Add =/path for a default checkout folder.",
            valid=configuration_error,
        )
    )
    agent_kind = plugin.setting(
        Setting(
            name="agentKind",
            value_type=str,
            default="general",
            label="Default agent kind",
            description="The agent kind selected when starting a task.",
        )
    )
    place = plugin.setting(
        Setting(
            name="place",
            value_type=str,
            default="local",
            label="Default place",
            description="The place selected when starting a task.",
        )
    )
    harness = plugin.setting(
        Setting(
            name="harness",
            value_type=str,
            default="",
            label="Fallback harness",
            description="Harness for an agent kind that leaves it open. "
            "Leave empty to use the first enabled harness.",
        )
    )
    limit = plugin.setting(
        Setting(
            name="maxWorking",
            value_type=int,
            default=3,
            minimum=1,
            label="Working tasks",
            description="How many tasks can work at once before new tasks wait.",
        )
    )
    queue = TaskQueue(plugin, Settings(repositories, agent_kind, place, harness, limit))
    await queue.load()
    plugin.topic("changed", NoParams, "The assigned issues, task queue or session links changed.")

    @plugin.method("list")
    async def list_tasks(params: ListTasks) -> TaskList:
        """The assigned issues, task states and defaults. Set refresh to read GitHub now."""
        if params.refresh:
            await queue.refresh()
        return queue.listing()

    @plugin.method("start", finish_on_disconnect=True)
    async def start(params: StartTask) -> Task:
        """Request a session for an assigned issue, using the next free slot in the queue."""
        return await queue.start(params)

    @plugin.method("remove", finish_on_disconnect=True)
    async def remove(params: TaskRef) -> Task:
        """Take a waiting task out of the queue."""
        return await queue.remove(params)

    plugin.watch(repositories, queue.repositories_changed)
    plugin.watch(agent_kind, queue.defaults_changed)
    plugin.watch(place, queue.defaults_changed)
    plugin.watch(limit, queue.limit_changed)
    plugin.run(queue.run)
    plugin.contribute(SETUP, TasksSetup(queue))
