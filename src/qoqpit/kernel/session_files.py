"""A session's files, read on the place that holds its folder: the folders' entries and one
file's content, never anything outside the folder and never a change to it.

The place runs `FILES`, a program of the standard library only, so that a remote place needs
Python and nothing else. It resolves every path, links included, and refuses one that ends
outside the session's folder or in the version control's own folder, which it leaves out; a
link that points there is listed as a link and not followed. It then opens the path one name
at a time from the folder, following no link, so that a link changed meanwhile is not
followed either. What Git ignores is marked.
A file's kind is told from its first bytes; a file too large, or not text, an image or a
PDF, is described by its size and kind and not read.
"""

import base64
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, Literal

from pydantic import Field, ValidationError

from qoqpit.kernel.api.table import ApiModel, Namespace
from qoqpit.kernel.places import PlaceError
from qoqpit.kernel.session_placement import worktree_host
from qoqpit.kernel.session_records import SessionRecord, refused

if TYPE_CHECKING:
    from qoqpit.kernel.sessions import Sessions

TEXT_LIMIT = 1024 * 1024
"""The largest text shown, in bytes."""
MEDIA_LIMIT = 10 * 1024 * 1024
"""The largest image or PDF shown, in bytes."""
ENTRY_LIMIT = 2000
"""The most entries of one folder listed."""
FOLDER_LIMIT = 64
"""The most folders read at once."""
TIME_LIMIT = 10.0
"""Seconds the place has to read them."""

# On the place: FILES list <root> <limit> <folder>... or FILES read <root> <path> <text> <media>.
FILES = r"""
import base64, errno, json, os, posixpath, stat, subprocess, sys

OUTSIDE, MISSING, NOT_FOLDER, NOT_FILE, UNREADABLE = 5, 2, 6, 7, 8
FOLDER = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
IMAGES = ((b"\x89PNG\r\n\x1a\n", "image/png"), (b"\xff\xd8\xff", "image/jpeg"),
          (b"GIF87a", "image/gif"), (b"GIF89a", "image/gif"), (b"BM", "image/bmp"),
          (b"\x00\x00\x01\x00", "image/x-icon"))

def inside(root, path):
    return path == root or path.startswith(root.rstrip("/") + "/")

def versioned(path):
    return any(name.lower() == ".git" for name in path.split("/"))

def located(root, relative):
    path = os.path.realpath(os.path.join(root, relative))
    if versioned(relative) or not inside(root, path):
        return None
    real = os.path.relpath(path, root)
    return None if versioned(real) else real

def opened(root, real, flags):
    names = [] if real == "." else real.split("/")
    fd = os.open(root, FOLDER)
    try:
        for name in names[:-1]:
            fd, parent = os.open(name, FOLDER, dir_fd=fd), fd
            os.close(parent)
        return os.open(names[-1], flags | os.O_NOFOLLOW, dir_fd=fd) if names else os.dup(fd)
    finally:
        os.close(fd)

def failure(error):
    if isinstance(error, (FileNotFoundError, NotADirectoryError)):
        return "missing"
    return "outside" if error.errno == errno.ELOOP else "unreadable"

def described(root, real):
    parent, name = posixpath.split(real) if real != "." else (".", "")
    fd = opened(root, parent or ".", FOLDER)
    try:
        return os.stat(name, dir_fd=fd, follow_symlinks=False) if name else os.fstat(fd)
    finally:
        os.close(fd)

def entry(root, real, relative, item):
    record = {"name": item.name, "path": posixpath.join(relative, item.name)}
    try:
        info = item.stat(follow_symlinks=False)
    except OSError:
        return {**record, "kind": "link", "size": None, "modified": None}, True
    followed = stat.S_ISLNK(info.st_mode)
    if followed:
        link = {**record, "kind": "link", "size": None, "modified": info.st_mtime_ns}
        target = located(root, posixpath.join(real, item.name))
        if target is None:
            return link, True
        try:
            info = described(root, target)
        except OSError:
            return link, True
        if stat.S_ISLNK(info.st_mode):
            return link, True
    kind = "folder" if stat.S_ISDIR(info.st_mode) else "file"
    size = info.st_size if kind == "file" else None
    return {**record, "kind": kind, "size": size, "modified": info.st_mtime_ns}, followed

def ignored(root, paths):
    if not paths:
        return set()
    try:
        found = subprocess.run(["git", "-C", root, "check-ignore", "-z", "--stdin"],
                               input="\0".join(paths).encode(), capture_output=True, timeout=3)
    except (OSError, subprocess.SubprocessError):
        return set()
    return {path for path in found.stdout.decode(errors="replace").split("\0") if path}

def listing(root, relative, limit):
    real = located(root, relative)
    if real is None:
        return {"path": relative, "error": "outside"}
    try:
        fd = opened(root, real, os.O_RDONLY | os.O_DIRECTORY)
    except OSError as error:
        return {"path": relative, "error": failure(error)}
    try:
        with os.scandir(fd) as items:
            found = [entry(root, real, relative, item)
                     for item in items if not versioned(item.name)]
    except OSError:
        return {"path": relative, "error": "unreadable"}
    finally:
        os.close(fd)
    found.sort(key=lambda each: (each[0]["kind"] != "folder", each[0]["name"].lower(),
                                 each[0]["name"]))
    shown = found[:limit]
    # Git is asked of the resolved path, a real folder with its slash, never beyond a link.
    checked = [posixpath.normpath(posixpath.join(real, each["name"]))
               + ("/" if each["kind"] == "folder" and not link else "") for each, link in shown]
    hidden = ignored(root, checked)
    for (each, _), name in zip(shown, checked):
        each["ignored"] = name in hidden
    return {"path": relative, "entries": [each for each, _ in shown],
            "truncated": len(found) > limit}

def kind_of(name, head):
    if head.startswith(b"%PDF-"):
        return "pdf", "application/pdf"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image", "image/webp"
    for magic, mime in IMAGES:
        if head.startswith(magic):
            return "image", mime
    if b"\0" in head:
        return "binary", "application/octet-stream"
    try:
        head.decode("utf-8")
    except UnicodeDecodeError as error:
        if error.start < len(head) - 4:
            return "binary", "application/octet-stream"
    if name.lower().endswith(".svg"):
        return "image", "image/svg+xml"
    return "text", "text/plain"

def reading(root, relative, text_limit, media_limit):
    real = located(root, relative)
    if real is None:
        sys.exit(OUTSIDE)
    try:
        fd = opened(root, real, os.O_RDONLY | os.O_NONBLOCK)
    except OSError as error:
        sys.exit({"missing": MISSING, "outside": OUTSIDE}.get(failure(error), UNREADABLE))
    info = os.fstat(fd)
    if not stat.S_ISREG(info.st_mode):
        sys.exit(NOT_FILE)
    with os.fdopen(fd, "rb") as file:
        head = file.read(8192)
        kind, mime = kind_of(real, head)
        limit = {"text": text_limit, "image": media_limit, "pdf": media_limit}.get(kind, 0)
        large = kind != "binary" and info.st_size > limit
        data = None
        if kind != "binary" and not large:
            data = base64.b64encode(head + file.read(limit + 1 - len(head))).decode()
    return {"path": relative, "size": info.st_size,
            "modified": info.st_mtime_ns, "kind": kind, "mime": mime, "large": large, "data": data}

def main(mode, root, *arguments):
    root = os.path.realpath(root)
    if not os.path.isdir(root):
        sys.exit(NOT_FOLDER)
    if mode == "list":
        limit, *folders = arguments
        return {"folders": [listing(root, each, int(limit)) for each in folders]}
    path, text_limit, media_limit = arguments
    return reading(root, path, int(text_limit), int(media_limit))

if __name__ == "__main__":
    print(json.dumps(main(*sys.argv[1:])))
"""
EXITS = {
    2: "there is no such file in the session's folder",
    5: "the path is outside the session's folder",
    6: "the session's folder is not there",
    7: "the path is not a file",
    8: "the file cannot be read",
    127: "the computer has no python3 to read the files",
}

Kind = Literal["folder", "file", "link"]


class FileEntry(ApiModel):
    name: str
    path: str
    """Relative to the session's folder."""
    kind: Kind
    """A link is one that points outside the folder, into the version control's folder, or to
    nothing, and is not followed."""
    size: int | None
    modified: int | None
    """When it last changed, in nanoseconds since the epoch."""
    ignored: bool = False
    """Whether the repository ignores it."""


class FolderListing(ApiModel):
    path: str
    entries: list[FileEntry] = Field(default_factory=list)
    truncated: bool = False
    """Whether more entries were there than listed."""
    error: Literal["outside", "missing", "unreadable"] | None = None


class FolderListings(ApiModel):
    folders: list[FolderListing]


class SessionFolders(ApiModel):
    id: str
    folders: list[str] = Field(min_length=1, max_length=FOLDER_LIMIT)
    """Folders relative to the session's folder; "" is the folder itself."""


class SessionFile(ApiModel):
    id: str
    path: str


class FileContent(ApiModel):
    path: str
    size: int
    modified: int
    kind: Literal["text", "image", "pdf", "binary"]
    mime: str
    large: bool
    """Too large to be shown; `data` is then null."""
    data: str | None
    """The content, base64; null for one too large or not text, an image or a PDF."""


def relative(path: str, id: str) -> str:
    """`path` as one under the session's folder; an absolute path, one with a NUL, one that
    climbs out or one in the version control's folder is refused."""
    pure = PurePosixPath(path)
    versioned = any(name.lower() == ".git" for name in pure.parts)
    if "\0" in path or pure.is_absolute() or ".." in pure.parts or versioned:
        raise refused("the path is outside the session's folder", id=id, path=path)
    return "" if str(pure) == "." else str(pure)


async def run(sessions: "Sessions", record: SessionRecord, *arguments: str) -> bytes:
    """Run `FILES` on the place's host in the session's folder, which is its worktree when it
    has one; a failure is a refusal."""
    sessions.sources.require_place_running(record.place)
    host = worktree_host(sessions.sources.place(record.place))
    command = ["python3", "-I", "-c", FILES, arguments[0], record.folder, *arguments[1:]]
    try:
        result = await host.run(command, TIME_LIMIT)
    except (OSError, PlaceError) as error:
        raise refused(str(error), id=record.id) from None
    if result.timed_out:
        raise refused("the computer took too long to read the files", id=record.id)
    if result.exit_code != 0:
        reason = EXITS.get(result.exit_code or -1, "the computer could not read the files")
        raise refused(reason, id=record.id)
    return result.stdout


async def listings(sessions: "Sessions", params: SessionFolders) -> FolderListings:
    record = sessions.record(params.id)
    folders = [relative(folder, params.id) for folder in params.folders]
    stdout = await run(sessions, record, "list", str(ENTRY_LIMIT), *folders)
    try:
        return FolderListings.model_validate_json(stdout)
    except ValidationError:
        raise refused("the computer did not return the folders", id=params.id) from None


async def content(sessions: "Sessions", params: SessionFile) -> FileContent:
    record = sessions.record(params.id)
    path = relative(params.path, params.id)
    stdout = await run(sessions, record, "read", path, str(TEXT_LIMIT), str(MEDIA_LIMIT))
    try:
        found = FileContent.model_validate_json(stdout)
    except ValidationError:
        raise refused("the computer did not return the file", id=params.id) from None
    if found.data is not None:
        limit = TEXT_LIMIT if found.kind == "text" else MEDIA_LIMIT
        data = base64.b64decode(found.data)
        if len(data) > limit:  # it grew while it was read
            return found.model_copy(update={"large": True, "data": None})
    return found


def declare(kernel: Namespace, sessions: "Sessions") -> None:
    @kernel.method("sessions.files.list")
    async def list_files(params: SessionFolders) -> FolderListings:
        """The entries of folders under the session's folder, each read on its place: its
        folders first, then its files, by name. The version control's folder is left out,
        what the repository ignores is marked, and a link that points outside the folder is
        listed as a link and not followed. Reading only."""
        return await listings(sessions, params)

    @kernel.method("sessions.files.read")
    async def read_file(params: SessionFile) -> FileContent:
        """A file under the session's folder, with its size, kind and, for text, an image or
        a PDF within its limit, its content. A path or link that ends outside the folder, or
        in the version control's folder, is refused. Reading only."""
        return await content(sessions, params)
