"""Keep a history of snapshots on a dedicated branch of a private Git repository."""

import json
import os
import re
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from subprocess import CompletedProcess
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit
from uuid import UUID

import anyio
import anyio.to_thread

from qoqpit.plugin_api import (
    COPY_DESTINATIONS,
    MAX_COPY_FILE_BYTES,
    BeforeKeep,
    CopyChangedError,
    CopyError,
    CopyFile,
    CopyHead,
    CopySnapshot,
    Plugin,
    Setting,
)

BRANCH = "qoqpit-backup"
REF = f"refs/heads/{BRANCH}"
MANIFEST = "copy.json"
MISSING_REF = 2
ADDRESS_HELP = "Use an absolute local path, an SSH address or an HTTPS repository URL."
LOGIN_PART = r"[A-Za-z0-9_][A-Za-z0-9_.-]*"
SCP = re.compile(rf"(?:{LOGIN_PART}@)?{LOGIN_PART}:[^:?#][^?#]*")
CONTROL = re.compile(r"[\x00-\x1f\x7f]")


def _address_problem(address: str) -> str | None:
    value = address.strip()
    if not value:
        return None
    if CONTROL.search(value):
        return ADDRESS_HELP
    if Path(value).is_absolute():
        return None
    if any(char.isspace() for char in value):
        return ADDRESS_HELP
    if "://" not in value:
        return None if SCP.fullmatch(value) else ADDRESS_HELP
    return _url_problem(value)


def _url_problem(value: str) -> str | None:
    try:
        parsed = urlsplit(value)
        host, port = parsed.hostname, parsed.port
    except ValueError:
        return ADDRESS_HELP
    if (
        not host
        or host.startswith("-")
        or port == 0
        or parsed.path in {"", "/"}
        or parsed.scheme not in {"https", "ssh"}
        or parsed.query
        or parsed.fragment
    ):
        return ADDRESS_HELP
    if parsed.password is not None or (parsed.scheme == "https" and parsed.username is not None):
        return "Choose a Git URL without credentials and use your existing Git login."
    if parsed.username is not None and not re.fullmatch(LOGIN_PART, parsed.username):
        return ADDRESS_HELP
    return None


REPOSITORY = Setting(
    name="repository",
    value_type=str,
    default="",
    label="Backup repository",
    description="Private Git repository reached by an absolute path, SSH or HTTPS.",
    listed=False,
    valid=_address_problem,
)


def setup(plugin: Plugin) -> None:
    setting = plugin.setting(REPOSITORY)
    plugin.contribute(COPY_DESTINATIONS, GitCopies(lambda: plugin.value(setting)))


class GitCopies:
    id = "git"

    def __init__(self, repository: Callable[[], str]) -> None:
        self._repository = repository

    @property
    def address(self) -> str:
        return self._repository().strip()

    def check_address(self, address: str) -> None:
        _repository(address)

    async def latest(self, address: str) -> CopyHead | None:
        repository = _repository(address)
        with TemporaryDirectory(prefix="qoqpit-copy-") as temporary:
            work = Path(temporary)
            revision = await _tip(work, repository)
            if revision is None:
                return None
            await _init(work)
            await _fetch(work, repository, revision)
            head, _ = await _manifest(work, revision)
            return head

    async def read(self, address: str, *, expected: CopyHead) -> CopySnapshot:
        repository = _repository(address)
        with TemporaryDirectory(prefix="qoqpit-copy-") as temporary:
            work = Path(temporary)
            await _init(work)
            await _fetch(work, repository, expected.revision)
            head, omitted = await _manifest(work, expected.revision)
            if head != expected:
                raise _changed()
            files = await _read_files(work, head.revision)
            return CopySnapshot(head.installation, files, omitted)

    async def keep(
        self,
        address: str,
        snapshot: CopySnapshot,
        *,
        expected: CopyHead | None,
        before_keep: BeforeKeep | None = None,
    ) -> CopyHead:
        repository = _repository(address)
        revision = expected.revision if expected is not None else None
        if expected is not None and snapshot.installation != expected.installation:
            raise CopyChangedError(
                "Choose another destination because this one holds another installation's copy."
            )
        with TemporaryDirectory(prefix="qoqpit-copy-") as temporary:
            work = Path(temporary)
            if await _tip(work, repository) != revision:
                raise _changed()
            await _init(work)
            omitted: tuple[PurePosixPath, ...] = ()
            if revision is not None:
                await _fetch(work, repository, revision)
                current, omitted = await _manifest(work, revision)
                if current != expected:
                    raise _changed()
                await _git(work, "update-ref", "HEAD", revision)
            created = datetime.now(UTC)
            await anyio.to_thread.run_sync(_stage, work, snapshot, created)
            paths = [MANIFEST, "data"] if snapshot.files else [MANIFEST]
            await _git(work, "add", "-f", "--", *paths)
            unchanged = await _git(
                work, "diff", "--cached", "--quiet", "--", "data", allowed=(0, 1)
            )
            if expected is not None and unchanged.returncode == 0 and snapshot.omitted == omitted:
                if await _tip(work, repository) != revision:
                    raise _changed()
                return expected
            await _git(
                work,
                "-c",
                "user.name=Qoqpit",
                "-c",
                "user.email=qoqpit@localhost",
                "commit",
                "-qm",
                "Keep Qoqpit data",
            )
            revision_after = (await _git(work, "rev-parse", "HEAD")).stdout.decode("ascii").strip()
            head = CopyHead(revision_after, snapshot.installation, created)
            if before_keep is not None:
                await before_keep(head)
            await _push(work, repository, revision)
            return head


def _repository(address: str) -> str:
    repository = address.strip()
    if not repository:
        raise CopyError(ADDRESS_HELP)
    if problem := _address_problem(repository):
        raise CopyError(problem)
    return repository


async def _manifest(work: Path, revision: str) -> tuple[CopyHead, tuple[PurePosixPath, ...]]:
    found = await _git(work, "show", f"{revision}:{MANIFEST}", allowed=(0, 128))
    try:
        value = json.loads(found.stdout)
        version = value["version"]
        installation = UUID(hex=value["installation"]).hex
        names = value.get("omitted", [])
        timestamp = value.get("created")
        created = datetime.fromisoformat(timestamp) if timestamp is not None else None
    except (ValueError, KeyError, TypeError, AttributeError):
        raise _unreadable() from None
    if type(version) is not int or version != 1 or not isinstance(names, list):
        raise _unreadable()
    if created is not None and created.tzinfo is None:
        raise _unreadable()
    if not all(isinstance(name, str) for name in names):
        raise _unreadable()
    omitted = tuple(_path(name) for name in names)
    return CopyHead(revision, installation, created), omitted


async def _read_files(work: Path, revision: str) -> dict[PurePosixPath, CopyFile]:
    tree = await _git(work, "ls-tree", "-rlz", revision, "--", "data/")
    files = {}
    for entry in tree.stdout.split(b"\0")[:-1]:
        name, oid, executable = _blob(entry)
        if name in files:
            raise _unreadable()
        found = await _git(work, "cat-file", "blob", oid)
        files[name] = CopyFile(found.stdout, executable)
    return files


def _blob(entry: bytes) -> tuple[PurePosixPath, str, bool]:
    match = re.fullmatch(
        rb"(100644|100755) blob ([a-f0-9]{40}) +([0-9]+)\tdata/(.+)", entry, re.DOTALL
    )
    if match is None or int(match[3]) > MAX_COPY_FILE_BYTES:
        raise _unreadable()
    try:
        return _path(match[4].decode()), match[2].decode("ascii"), match[1] == b"100755"
    except UnicodeError:
        raise _unreadable() from None


def _path(text: str) -> PurePosixPath:
    name = PurePosixPath(text)
    if (
        name.as_posix() != text
        or name.is_absolute()
        or not name.parts
        or any(part.startswith(".") or "\\" in part or "\0" in part for part in name.parts)
    ):
        raise _unreadable()
    return name


def _unreadable() -> CopyChangedError:
    return CopyChangedError("Choose a destination with a readable Git backup branch.")


def _changed() -> CopyChangedError:
    return CopyChangedError("Check the latest copy because the Git backup branch moved.")


async def _init(work: Path) -> None:
    await _git(work, "init", "-q", "--template=", "-b", BRANCH)


async def _tip(work: Path, repository: str) -> str | None:
    found = await _git(
        work,
        "ls-remote",
        "--refs",
        "--exit-code",
        repository,
        REF,
        repository=repository,
        allowed=(0, MISSING_REF),
    )
    if found.returncode == MISSING_REF:
        return None
    match = re.fullmatch(rb"([0-9a-f]{40})\t" + REF.encode("ascii") + rb"\n", found.stdout)
    if match is None:
        raise CopyChangedError("Choose a Git repository with a supported backup revision format.")
    return match[1].decode("ascii")


async def _fetch(work: Path, repository: str, revision: str) -> None:
    fetched = await _git(
        work,
        "fetch",
        "-q",
        "--no-tags",
        "--no-recurse-submodules",
        repository,
        REF,
        repository=repository,
        allowed=(0, 128),
    )
    if fetched.returncode != 0:
        if await _tip(work, repository) != revision:
            raise _changed()
        raise CopyError(
            "Git could not read the backup branch, so check the repository's read access."
        )
    current = (await _git(work, "rev-parse", "FETCH_HEAD")).stdout.decode("ascii").strip()
    if current != revision:
        raise _changed()


async def _push(work: Path, repository: str, revision: str | None) -> None:
    if await _tip(work, repository) != revision:
        raise _changed()
    pushed = await _git(
        work, "push", "-q", repository, f"HEAD:{REF}", repository=repository, allowed=(0, 1, 128)
    )
    if pushed.returncode:
        if await _tip(work, repository) != revision:
            raise _changed()
        raise CopyError("Git refused the copy, so check write access to the backup branch.")


def _stage(work: Path, snapshot: CopySnapshot, created: datetime) -> None:
    for name, file in snapshot.files.items():
        target = work / "data" / _path(name.as_posix())
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(file.content)
        if file.executable:
            target.chmod(0o700)
    manifest = {
        "version": 1,
        "installation": snapshot.installation,
        "created": created.isoformat(),
        "omitted": [path.as_posix() for path in snapshot.omitted],
    }
    (work / MANIFEST).write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")


def _environment(repository: str | None) -> dict[str, str]:
    env = {name: os.environ[name] for name in ("PATH", "LANG") if name in os.environ}
    env.update(GIT_TERMINAL_PROMPT="0", GIT_DEFAULT_HASH="sha1")
    if repository is None or Path(repository).is_absolute():
        env.update(GIT_ALLOW_PROTOCOL="file", GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
    else:
        for name in ("HOME", "XDG_CONFIG_HOME", "SSH_AUTH_SOCK"):
            if name in os.environ:
                env[name] = os.environ[name]
        env.update(
            GIT_ALLOW_PROTOCOL="ssh:https",
            GIT_SSH_COMMAND="ssh -o BatchMode=yes -o StrictHostKeyChecking=yes",
            GCM_INTERACTIVE="Never",
        )
    return env


async def _git(
    work: Path, *args: str, repository: str | None = None, allowed: tuple[int, ...] = (0,)
) -> CompletedProcess[bytes]:
    env = _environment(repository)
    options = [] if env["GIT_ALLOW_PROTOCOL"] == "file" else ["-c", "core.hooksPath=/dev/null"]
    try:
        with anyio.fail_after(30):
            result = await anyio.run_process(
                ["git", *options, *args], cwd=work, env=env, check=False
            )
    except (OSError, TimeoutError) as error:
        raise CopyError(
            "Git could not run, so check that it is installed and the repository is available."
        ) from error
    if result.returncode not in allowed:
        raise CopyError(
            "Git could not access the copy, so check the repository and your Git login."
        )
    return result
