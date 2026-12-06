"""Read assigned and tracked issues with the signed-in GitHub CLI."""

import os
from collections.abc import Collection
from dataclasses import dataclass, field
from typing import Literal

import anyio
from pydantic import BaseModel, TypeAdapter, ValidationError

from .records import NUMBER, Issue

GH_TIME = 20


class ReadError(Exception):
    pass


class Assignee(BaseModel):
    login: str


class GhIssue(BaseModel):
    number: NUMBER
    title: str
    body: str | None
    html_url: str
    state: Literal["open", "closed"]
    assignees: list[Assignee]
    pull_request: object | None = None


PAGES = TypeAdapter(list[list[GhIssue]])


async def gh(*args: str) -> bytes:
    try:
        with anyio.fail_after(GH_TIME):
            result = await anyio.run_process(
                ["gh", "api", *args],
                env={**os.environ, "GH_PROMPT_DISABLED": "1"},
                check=False,
            )
    except FileNotFoundError as error:
        raise ReadError("GitHub CLI (gh) is unavailable.") from error
    except TimeoutError as error:
        raise ReadError("GitHub did not answer in time.") from error
    except OSError as error:
        raise ReadError("GitHub CLI (gh) could not run.") from error
    if result.returncode:
        raise ReadError("GitHub CLI (gh) could not read this source. Check sign-in and access.")
    return result.stdout


async def assigned(repository: str, login: str) -> list[Issue]:
    data = await gh(
        "--paginate",
        "--slurp",
        "-X",
        "GET",
        f"repos/{repository}/issues",
        "-f",
        "state=open",
        "-f",
        f"assignee={login}",
        "-F",
        "per_page=100",
    )
    return [
        Issue(
            repository=repository,
            number=item.number,
            title=item.title,
            body=item.body or "",
            url=item.html_url,
        )
        for page in PAGES.validate_json(data)
        for item in page
        if (
            item.state == "open"
            and item.pull_request is None
            and any(person.login.casefold() == login.casefold() for person in item.assignees)
        )
    ]


@dataclass
class Reading:
    issues: dict[str, Issue] = field(default_factory=dict)
    read: set[str] = field(default_factory=set)
    open: set[str] = field(default_factory=set)
    closed: set[str] = field(default_factory=set)
    errors: dict[str, str] = field(default_factory=dict)

    async def repository(self, repository: str, login: str, tracked: Collection[Issue]) -> None:
        try:
            seen = await assigned(repository, login)
        except (ReadError, ValidationError) as error:
            self.errors[repository] = reason(error)
            return
        self.read.add(repository)
        self.issues.update((issue.key, issue) for issue in seen)
        self.open.update(issue.key for issue in seen)
        for issue in tracked:
            if issue.repository == repository and issue.key not in self.issues:
                await self.track(issue)

    async def track(self, issue: Issue) -> None:
        try:
            data = await gh(f"repos/{issue.repository}/issues/{issue.number}")
            actual = GhIssue.model_validate_json(data)
        except (ReadError, ValidationError) as error:
            self.errors[issue.key] = reason(error)
            return
        if actual.number != issue.number or actual.pull_request is not None:
            self.errors[issue.key] = "GitHub returned a different issue."
        else:
            (self.closed if actual.state == "closed" else self.open).add(issue.key)


def reason(error: ReadError | ValidationError) -> str:
    return str(error) if isinstance(error, ReadError) else "GitHub returned an unreadable issue."


async def signed_in() -> str:
    login = (await gh("user", "--jq", ".login")).decode().strip()
    if not login.isascii() or not login.replace("-", "").replace("_", "").isalnum():
        raise ReadError("GitHub did not return the signed-in account.")
    return login


async def read_issues(repositories: Collection[str], tracked: Collection[Issue]) -> Reading:
    result = Reading()
    if not repositories and not tracked:
        return result
    try:
        login = await signed_in()
    except (ReadError, UnicodeError) as error:
        result.errors["GitHub"] = (
            str(error) if isinstance(error, ReadError) else "GitHub returned an unreadable account."
        )
        return result
    for repository in repositories:
        await result.repository(repository, login, tracked)
    # Previously accepted tasks keep their place when the repository list changes.
    for issue in tracked:
        if issue.repository not in repositories:
            await result.track(issue)
    return result
