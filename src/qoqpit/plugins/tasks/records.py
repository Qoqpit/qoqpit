"""The Tasks API and the durable intent of each requested start."""

import json
import re
import unicodedata
from collections.abc import Iterable
from typing import Annotated, Literal

from pydantic import Field

from qoqpit.plugin_api import ApiModel, RpcError

NUMBER = Annotated[int, Field(gt=0)]
REPO = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_-]*/[a-zA-Z0-9_][a-zA-Z0-9_.-]*")
TaskState = Literal["notStarted", "waiting", "working", "finished"]
Phase = Literal["waiting", "starting", "working", "finished", "failed", "blocked"]


class TaskRef(ApiModel):
    repository: str
    number: NUMBER

    @property
    def key(self) -> str:
        return f"{self.repository.lower()}#{self.number}"


class Issue(TaskRef):
    title: str
    body: str
    url: str

    def first_message(self) -> str:
        return (
            f"{self.title}\n\n{self.body}\n\n{self.url}"
            if self.body
            else f"{self.title}\n\n{self.url}"
        )

    def branch(self) -> str:
        title = unicodedata.normalize("NFKD", self.title).encode("ascii", "ignore").decode()
        slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:48].rstrip("-")
        return f"task-{self.number}-{slug or 'issue'}"


class StartTask(TaskRef):
    kind: str | None = None
    place: str | None = None
    folder: str | None = None


class ListTasks(ApiModel):
    refresh: bool = False


class Task(TaskRef):
    title: str
    url: str
    state: TaskState
    session: str | None = None
    reason: str | None = None
    can_start: bool = False
    can_remove: bool = False


class Defaults(ApiModel):
    kind: str
    place: str
    folders: dict[str, str]


class TaskList(ApiModel):
    tasks: list[Task]
    defaults: Defaults
    errors: dict[str, str]
    loading: bool


class Create(ApiModel):
    operation_key: str
    harness: str
    kind: str
    place: str
    folder: str
    name: str
    workspace: Literal["worktree"] = "worktree"
    worktree_branch: str
    message: str


class Attempt(ApiModel):
    issue: Issue
    create: Create
    phase: Phase = "waiting"
    session: str | None = None
    reason: str | None = None

    def task(self) -> Task:
        state: TaskState = "notStarted"
        if self.phase in ("waiting", "starting", "blocked"):
            state = "waiting"
        elif self.phase == "working":
            state = "working"
        elif self.phase == "finished":
            state = "finished"
        return task(
            self.issue,
            state,
            session=self.session,
            reason=self.reason,
            can_start=self.phase == "failed",
            can_remove=self.phase == "waiting",
        )


class State(ApiModel):
    requests: dict[str, Attempt] = Field(default_factory=dict)
    queue: list[str] = Field(default_factory=list)


def task(issue: Issue, state: TaskState, **fields: str | bool | None) -> Task:
    return Task.model_validate(
        {
            **issue.model_dump(exclude={"body"}),
            "state": state,
            **fields,
        }
    )


def repositories(value: str) -> dict[str, str]:
    """The repositories of the setting's value, each with the folder a task in it starts in
    ('' for none). The value is a JSON object keyed by owner/name, each with an optional
    `folder`, as Settings writes its rows; the earlier `owner/name=/path, ...` form is read
    too, until `rows` rewrites it."""
    text = value.strip()
    if not text.startswith("{"):
        entries = filter(None, map(str.strip, text.split(",")))
        return _named(entry.partition("=") for entry in entries)
    try:
        listed = json.loads(text)
    except json.JSONDecodeError:
        raise ValueError("the repositories are not a list Settings can read") from None
    if not isinstance(listed, dict) or not all(isinstance(each, dict) for each in listed.values()):
        raise ValueError("the repositories are not a list Settings can read")
    folders = [(name, "=", each.get("folder", "")) for name, each in listed.items()]
    if not all(isinstance(folder, str) for _, _, folder in folders):
        raise ValueError("a repository's folder is not a path")
    return _named(folders)


def _named(entries: Iterable[tuple[str, str, str]]) -> dict[str, str]:
    result: dict[str, str] = {}
    for name, _, folder in entries:
        repository = name.strip().lower()
        if not REPO.fullmatch(repository) or ".." in repository:
            raise ValueError(f"{repository!r} is not a repository in owner/name form")
        if repository in result:
            raise ValueError(f"{repository} is listed twice")
        result[repository] = folder.strip()
    return result


def rows(value: str) -> str | None:
    """The value of the earlier `owner/name=/path, ...` form as the rows Settings edits, or
    None when it is already rows, empty, or does not fit."""
    if not value.strip() or value.strip().startswith("{") or configuration_error(value):
        return None
    named = repositories(value).items()
    return json.dumps({name: {"folder": folder} if folder else {} for name, folder in named})


def configuration_error(value: str) -> str | None:
    try:
        repositories(value)
    except ValueError as error:
        return str(error)
    return None


def refused(reason: str) -> RpcError:
    return RpcError(-32004, "Refused", {"reason": reason})
