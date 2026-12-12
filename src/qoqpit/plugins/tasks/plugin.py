"""The Tasks sidebar, settings and public methods. The default kind, place and harness of a
task are chosen from those the kernel lists now (`kinds`, `places`, `harnesses`)."""

from qoqpit.plugin_api import (
    SETUP,
    ItemField,
    NoParams,
    OfferedValue,
    OfferedValues,
    Plugin,
    Setting,
    SettingList,
)

from .queue import Settings, TaskQueue
from .records import ListTasks, StartTask, Task, TaskList, TaskRef, configuration_error, rows
from .setup_line import TasksSetup


async def setup(plugin: Plugin) -> None:
    repositories = plugin.setting(
        Setting(
            name="repositories",
            value_type=str,
            default="",
            label="GitHub repositories",
            description="The repositories whose issues assigned to you are tasks, each with"
            " the folder of its checkout that a task starts in, if you give one.",
            valid=configuration_error,
            items=SettingList(
                item="repository",
                fields=(
                    ItemField(name="repository", label="Repository", example="owner/app"),
                    ItemField(
                        name="folder", label="Folder", optional=True, example="/home/me/src/app"
                    ),
                ),
                shape="keyed",
            ),
        )
    )
    earlier = rows(plugin.value(repositories))
    if earlier is not None:
        await plugin.call("kernel.settings.set", {"key": repositories.key, "value": earlier})
    agent_kind = plugin.setting(
        Setting(
            name="agentKind",
            value_type=str,
            default="helpful-assistant",
            label="Default agent kind",
            description="The agent kind selected when starting a task.",
            offered="kinds",
        )
    )
    place = plugin.setting(
        Setting(
            name="place",
            value_type=str,
            default="local",
            label="Default place",
            description="The place selected when starting a task.",
            offered="places",
        )
    )
    harness = plugin.setting(
        Setting(
            name="harness",
            value_type=str,
            default="",
            label="Agent for tasks without a kind",
            description="The agent a task runs with when its agent kind names none.",
            offered="harnesses",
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

    @plugin.method("kinds")
    async def kinds(_params: NoParams) -> OfferedValues:
        """The kinds of agent a task may start as, which Default agent kind is chosen from."""
        listed = (await plugin.call("kernel.agentKinds.list"))["agentKinds"]
        return OfferedValues(values=[OfferedValue(value=k["id"], label=k["name"]) for k in listed])

    @plugin.method("places")
    async def places(_params: NoParams) -> OfferedValues:
        """The places a task may start in, which Default place is chosen from."""
        listed = (await plugin.call("kernel.terminals.list"))["places"]
        return OfferedValues(values=[OfferedValue(value=p["id"], label=p["name"]) for p in listed])

    @plugin.method("harnesses")
    async def harnesses(_params: NoParams) -> OfferedValues:
        """The harnesses enabled now, which Agent for tasks without a kind is chosen from;
        first the empty value, which stands for the first enabled harness and names it."""
        listed = (await plugin.call("kernel.harnesses.list"))["harnesses"]
        first = f"First enabled: {listed[0]['name']}" if listed else "The first harness enabled"
        return OfferedValues(
            values=[
                OfferedValue(value="", label=first),
                *(OfferedValue(value=h["id"], label=h["name"]) for h in listed),
            ]
        )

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
