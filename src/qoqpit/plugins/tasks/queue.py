"""Persist the FIFO and link each dispatched issue to its kernel session."""

from dataclasses import dataclass
from typing import Any
from uuid import uuid4

import anyio

from qoqpit.plugin_api import NoParams, Plugin, RpcError, Setting

from . import github
from .records import (
    Attempt,
    Create,
    Defaults,
    Issue,
    StartTask,
    State,
    Task,
    TaskList,
    TaskRef,
    refused,
    repositories,
    task,
)

FILE = "tasks.json"
ISSUE_INTERVAL = 120
SESSION_INTERVAL = 0.5
RETRY_INTERVAL = 5
INTERNAL_ERROR = -32603
ACTIVE = ("starting", "working", "blocked")


@dataclass(frozen=True)
class Settings:
    repositories: Setting[str]
    kind: Setting[str]
    place: Setting[str]
    harness: Setting[str]
    limit: Setting[int]


class TaskQueue:
    def __init__(self, plugin: Plugin, settings: Settings) -> None:
        self.plugin = plugin
        self.settings = settings
        self.state = State()
        self.issues: dict[str, Issue] = {}
        self.errors: dict[str, str] = {}
        self.open: set[str] = set()
        self.closed: set[str] = set()
        self.loaded = False
        self.lock = anyio.Lock()
        self.read_lock = anyio.Lock()
        self.dispatch = anyio.Event()
        self.read = anyio.Event()

    async def load(self) -> None:
        stored = await self.plugin.store.read(FILE, copy=True)
        if stored:
            self.state = State.model_validate(stored)
            return
        legacy = await self.plugin.store.read(FILE)
        self.state = State.model_validate(legacy)
        if legacy:
            await self.plugin.store.write(FILE, self.state.model_dump(mode="json"), copy=True)

    def defaults(self) -> Defaults:
        read = self.plugin.value
        return Defaults(
            kind=read(self.settings.kind),
            place=read(self.settings.place),
            folders=repositories(read(self.settings.repositories)),
        )

    def changed(self) -> None:
        self.plugin.publish("changed", NoParams())
        self.dispatch.set()

    def repositories_changed(self, _value: str, _device: str | None) -> None:
        self.read.set()
        self.defaults_changed(_value, _device)

    def defaults_changed(self, _value: str, _device: str | None) -> None:
        self.changed()

    def limit_changed(self, _value: int, _device: str | None) -> None:
        self.dispatch.set()

    def listing(self) -> TaskList:
        defaults = self.defaults()
        issues = {
            key: issue for key, issue in self.issues.items() if issue.repository in defaults.folders
        }
        tasks = {
            key: task(issue, "notStarted", can_start=key in self.open)
            for key, issue in issues.items()
        }
        for key, attempt in self.state.requests.items():
            if attempt.phase == "failed" and key not in issues:
                continue
            current = attempt.task()
            if key in issues:
                current = current.model_copy(
                    update={
                        "title": issues[key].title,
                        "can_start": current.can_start and key in self.open,
                    }
                )
            tasks[key] = current
        return TaskList(
            tasks=sorted(tasks.values(), key=lambda item: (item.repository, item.number)),
            defaults=defaults,
            errors=self.errors,
            loading=bool(defaults.folders) and not self.loaded,
        )

    async def save(self, requests: dict[str, Attempt], queue: list[str]) -> None:
        state = State(requests=requests, queue=queue)
        if state != self.state:
            with anyio.CancelScope(shield=True):
                await self.plugin.store.write(FILE, state.model_dump(mode="json"), copy=True)
                self.state = state
                self.changed()

    async def start(self, params: StartTask) -> Task:
        async with self.lock:
            key = params.key
            previous = self.state.requests.get(key)
            if previous is not None and previous.phase != "failed":
                raise refused("this task already has a start request")
            issue = self.issues.get(key)
            defaults = self.defaults()
            if issue is None or key not in self.open or issue.repository not in defaults.folders:
                raise refused("the issue is not open and assigned in a configured repository")
            attempt = await self.request(issue, params, defaults)
            await self.save({**self.state.requests, key: attempt}, [*self.state.queue, key])
            return attempt.task()

    async def request(self, issue: Issue, params: StartTask, defaults: Defaults) -> Attempt:
        kind = (defaults.kind if params.kind is None else params.kind).strip()
        place = (defaults.place if params.place is None else params.place).strip()
        folder = defaults.folders[issue.repository] if params.folder is None else params.folder
        if not kind or not place or not folder.strip():
            raise refused("choose an agent kind, a place and a repository folder")
        name = f"{issue.key} {' '.join(issue.title.split())}"[:200].rstrip()
        return Attempt(
            issue=issue,
            create=Create(
                operation_key=uuid4().hex,
                harness=await self.harness(kind),
                kind=kind,
                place=place,
                folder=folder.strip(),
                name=name,
                worktree_branch=issue.branch(),
                message=issue.first_message(),
            ),
        )

    async def harness(self, kind: str) -> str:
        entry = await self.plugin.call("kernel.agentKinds.get", {"id": kind})
        if entry["state"] != "ready":
            raise refused(entry["reason"] or "the agent kind is unavailable")
        chosen: str = entry["harness"] or self.plugin.value(self.settings.harness).strip()
        if chosen:
            return chosen
        enabled = (await self.plugin.call("kernel.harnesses.list"))["harnesses"]
        if not enabled:
            raise refused("enable a harness or choose an agent kind with a harness")
        first: str = enabled[0]["id"]
        return first

    async def remove(self, params: TaskRef) -> Task:
        async with self.lock:
            previous = self.state.requests.get(params.key)
            if previous is None or previous.phase != "waiting":
                raise refused("only waiting tasks can be removed")
            requests = self.state.requests.copy()
            del requests[params.key]
            await self.save(requests, [key for key in self.state.queue if key != params.key])
            issue = self.issues.get(params.key)
            available = issue is not None and params.key in self.open
            return task(issue or previous.issue, "notStarted", can_start=available)

    async def refresh(self) -> None:
        async with self.read_lock:
            configured = self.defaults().folders
            tracked = [
                attempt.issue
                for attempt in self.state.requests.values()
                if attempt.phase not in ("failed", "finished")
            ]
            reading = await github.read_issues(configured, tracked)
            async with self.lock:
                await self.apply_reading(reading)

    async def apply_reading(self, reading: github.Reading) -> None:
        previous = self.issues, self.errors, self.open
        self.issues = {
            key: issue for key, issue in self.issues.items() if issue.repository not in reading.read
        } | reading.issues
        self.errors = reading.errors
        self.open = reading.open
        self.closed.update(reading.closed)
        self.closed.difference_update(reading.open)
        requests = self.state.requests.copy()
        for key in reading.closed & requests.keys():
            if requests[key].phase in ("waiting", "working", "blocked"):
                requests[key] = requests[key].model_copy(update={"phase": "finished"})
        await self.save(requests, [key for key in self.state.queue if key not in reading.closed])
        finished_loading = not self.loaded and bool(self.defaults().folders)
        self.loaded = True
        if finished_loading or previous != (self.issues, self.errors, self.open):
            self.changed()

    async def run(self) -> None:
        async with anyio.create_task_group() as group:
            group.start_soon(self.watch_issues)
            group.start_soon(self.watch_sessions)

    async def watch_issues(self) -> None:
        while True:
            self.read = anyio.Event()
            await self.refresh()
            with anyio.move_on_after(ISSUE_INTERVAL):
                await self.read.wait()

    async def watch_sessions(self) -> None:
        while True:
            self.dispatch = anyio.Event()
            await self.finish_ended()
            selection = await self.reserve()
            if selection is not None:
                key, attempt = selection
                if await self.launch(key, attempt):
                    continue
                await anyio.sleep(RETRY_INTERVAL)
            elif any(attempt.phase in ACTIVE for attempt in self.state.requests.values()):
                with anyio.move_on_after(SESSION_INTERVAL):
                    await self.dispatch.wait()
            else:
                await self.dispatch.wait()

    async def finish_ended(self) -> None:
        if not any(attempt.phase == "working" for attempt in self.state.requests.values()):
            return
        result = await self.plugin.call("kernel.sessions.list")
        states = {session["id"]: session["state"] for session in result["sessions"]}
        async with self.lock:
            requests = self.state.requests.copy()
            for key, attempt in requests.items():
                if attempt.phase == "working" and states.get(attempt.session, "ended") == "ended":
                    requests[key] = attempt.model_copy(update={"phase": "finished"})
            await self.save(requests, self.state.queue)

    async def reserve(self) -> tuple[str, Attempt] | None:
        async with self.lock:
            for key, attempt in self.state.requests.items():
                if attempt.phase == "starting":
                    return key, attempt
            if not self.state.queue:
                return None
            active = sum(attempt.phase in ACTIVE for attempt in self.state.requests.values())
            key, *remaining = self.state.queue
            if active >= self.plugin.value(self.settings.limit) or key not in self.open:
                return None
            attempt = self.state.requests[key].model_copy(update={"phase": "starting"})
            await self.save({**self.state.requests, key: attempt}, remaining)
            return key, attempt

    async def launch(self, key: str, attempt: Attempt) -> bool:
        with anyio.CancelScope(shield=True):
            result = await self.create(attempt)
            if result is None:
                return False
            async with self.lock:
                if key in self.closed:
                    result = result.model_copy(update={"phase": "finished"})
                await self.save({**self.state.requests, key: result}, self.state.queue)
        return True

    async def create(self, attempt: Attempt) -> Attempt | None:
        try:
            session = await self.plugin.call(
                "kernel.sessions.create", attempt.create.model_dump(mode="json")
            )
        except RpcError as error:
            details = error.data if isinstance(error.data, dict) else {}
            reason = str(details.get("reason", error.message))
            if details.get("operation") == "uncertain":
                return await self.recover(attempt, details, reason)
            if error.code == INTERNAL_ERROR:
                return None
            return attempt.model_copy(update={"phase": "failed", "reason": reason})
        return link(attempt, session)

    async def recover(self, attempt: Attempt, details: dict[str, Any], reason: str) -> Attempt:
        id = details.get("id")
        if isinstance(id, str) and id:
            try:
                session = await self.plugin.call("kernel.sessions.get", {"id": id})
            except RpcError:
                return attempt.model_copy(update={"phase": "blocked", "reason": reason})
            return link(attempt, session, reason)
        return attempt.model_copy(update={"phase": "blocked", "reason": reason})


def link(attempt: Attempt, session: dict[str, Any], reason: str | None = None) -> Attempt:
    phase = "finished" if session["state"] == "ended" else "working"
    return attempt.model_copy(update={"phase": phase, "session": session["id"], "reason": reason})
