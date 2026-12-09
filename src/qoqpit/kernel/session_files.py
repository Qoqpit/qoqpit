"""A session's files, on the place that holds its folder: the folders' entries, one file's
content and a text file written by the person, never anything outside the folder.

The place runs `FILES`, a program of the standard library only, so that a remote place needs
Python and nothing else. It resolves every path, links included, and refuses one that ends
outside the session's folder or in the version control's own folder, which it leaves out; a
link that points there is listed as a link and not followed. It then opens the path one name
at a time from the folder, following no link, so that a link changed meanwhile is not
followed either. What Git ignores is marked.
A file's kind is told from its first bytes; a file too large, or not text, an image or a
PDF, is described by its size and kind and not read.
A text file is written in place, by the same rule and through the same opening: the new
text reaches the place as a launch file (`Place.prepare`), and the program writes it only
when the file is still text and has not changed since the person read it (`base`, its
`modified`); one that has is not written, and the answer says when it changed.
"""

import base64
from contextlib import suppress
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, Literal
from uuid import uuid4

from pydantic import Field, ValidationError

from qoqpit.kernel.api.table import REFUSED, ApiModel, Namespace, RpcError
from qoqpit.kernel.full_folders import full_record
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

# On the place: FILES list <root> <limit> <folder>..., FILES read <root> <path> <text> <media>
# or FILES write <root> <path> <staged> <base> <text>.
FILES = r"""
import base64, errno, json, os, posixpath, stat, subprocess, sys

OUTSIDE, MISSING, NOT_FOLDER, NOT_FILE, UNREADABLE = 5, 2, 6, 7, 8
UNWRITABLE, NOT_TEXT, READ_ONLY, FULL = 9, 10, 11, 12
WRITE_FAILURES = {errno.EACCES: UNWRITABLE, errno.EPERM: UNWRITABLE, errno.ETXTBSY: UNWRITABLE,
                  errno.EROFS: READ_ONLY, errno.ENOSPC: FULL, errno.EDQUOT: FULL,
                  errno.EISDIR: NOT_FILE, errno.ELOOP: OUTSIDE}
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

def write_failure(error):
    if isinstance(error, (FileNotFoundError, NotADirectoryError)):
        return MISSING
    return WRITE_FAILURES.get(error.errno, UNWRITABLE)

def replaced(file, data, earlier):
    try:
        file.seek(0)
        file.truncate()
        file.write(data)
        file.flush()
    except OSError as error:
        try:  # what was there goes back, in the room the new text did not fill
            file.seek(0)
            file.truncate()
            file.write(earlier)
            file.flush()
        finally:
            sys.exit(write_failure(error))

def writing(root, relative, staged, base, text_limit):
    real = located(root, relative)
    if real is None:
        sys.exit(OUTSIDE)
    if real == ".":
        sys.exit(NOT_FILE)
    try:
        fd = opened(root, real, os.O_RDWR | os.O_NONBLOCK)
    except OSError as error:
        sys.exit(write_failure(error))
    with os.fdopen(fd, "r+b") as file:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            sys.exit(NOT_FILE)
        earlier = file.read(text_limit + 1)
        if kind_of(real, earlier[:8192])[0] != "text" or len(earlier) > text_limit:
            sys.exit(NOT_TEXT)
        # Compared as a browser keeps the number, to about a quarter of a microsecond.
        conflict = float(info.st_mtime_ns) != float(base)
        if not conflict:
            with open(staged, "rb") as source:
                replaced(file, source.read(), earlier)
            info = os.fstat(fd)
    return {"path": relative, "size": info.st_size, "modified": info.st_mtime_ns,
            "conflict": conflict}

def main(mode, root, *arguments):
    root = os.path.realpath(root)
    if not os.path.isdir(root):
        sys.exit(NOT_FOLDER)
    if mode == "list":
        limit, *folders = arguments
        return {"folders": [listing(root, each, int(limit)) for each in folders]}
    if mode == "write":
        path, staged, base, text_limit = arguments
        return writing(root, path, staged, int(base), int(text_limit))
    path, text_limit, media_limit = arguments
    return reading(root, path, int(text_limit), int(media_limit))

if __name__ == "__main__":
    print(json.dumps(main(*sys.argv[1:])))
"""
FOLDER_MISSING = 6
EXITS = {
    2: "there is no such file in the session's folder",
    5: "the path is outside the session's folder",
    6: "the session's folder is not there",
    7: "the path is not a file",
    8: "the file cannot be read",
    9: "the computer does not let this file be written",
    10: "the file is not text that can be edited",
    11: "the session's folder is read-only on its computer",
    12: "the computer has no room left to write the file",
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


class FileWrite(ApiModel):
    id: str
    path: str
    text: str = Field(max_length=TEXT_LIMIT)
    """The file's new content, written in UTF-8 in place of all it holds."""
    base: int
    """The `modified` of the file as the person read it; a file changed since is not
    written."""


class FileWritten(ApiModel):
    path: str
    size: int
    modified: int
    """When it last changed, in nanoseconds since the epoch: the base of the next write."""


class WriteOutcome(FileWritten):
    conflict: bool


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
    has one, always as its full path; a failure is a refusal."""
    sessions.sources.require_place_running(record.place)
    record = await full_record(sessions, record.id)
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
        # The folder itself is missing: the refusal names it, and a client stops reading.
        missing = {"missing": record.folder} if result.exit_code == FOLDER_MISSING else {}
        raise refused(reason, id=record.id, **missing)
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


async def written(sessions: "Sessions", params: FileWrite) -> FileWritten:
    record = sessions.record(params.id)
    path = relative(params.path, params.id)
    data = params.text.encode()
    if len(data) > TEXT_LIMIT:
        raise refused("the text is too large to be written", id=params.id)
    sessions.sources.require_place_running(record.place)
    host = worktree_host(sessions.sources.place(record.place))
    launch = f"edit-{uuid4().hex}"
    try:
        folder = await host.prepare(launch, {"text": data})
    except (OSError, PlaceError) as error:
        raise refused(str(error), id=params.id) from None
    try:
        arguments = (path, f"{folder}/text", str(params.base), str(TEXT_LIMIT))
        stdout = await run(sessions, record, "write", *arguments)
    finally:
        with suppress(OSError, PlaceError):
            await host.discard(launch)
    try:
        found = WriteOutcome.model_validate_json(stdout)
    except ValidationError:
        raise refused("the computer did not say if the file was written", id=params.id) from None
    if found.conflict:
        reason = "the file changed on disk since it was read"
        changed = {"reason": reason, "id": params.id, "path": path, "modified": found.modified}
        raise RpcError(REFUSED, "Refused", changed)
    return FileWritten(path=found.path, size=found.size, modified=found.modified)


def declare(kernel: Namespace, sessions: "Sessions") -> None:
    @kernel.method("sessions.files.list")
    async def list_files(params: SessionFolders) -> FolderListings:
        """The entries of folders under the session's folder, each read on its place: its
        folders first, then its files, by name. The version control's folder is left out,
        what the repository ignores is marked, and a link that points outside the folder is
        listed as a link and not followed. Reading only. While the session's folder itself
        is not there, the refusal's data names it as `missing`."""
        return await listings(sessions, params)

    @kernel.method("sessions.files.read")
    async def read_file(params: SessionFile) -> FileContent:
        """A file under the session's folder, with its size, kind and, for text, an image or
        a PDF within its limit, its content. A path or link that ends outside the folder, or
        in the version control's folder, is refused. Reading only."""
        return await content(sessions, params)

    @kernel.method("sessions.files.write")
    async def write_file(params: FileWrite) -> FileWritten:
        """Write a text file under the session's folder, in place of all it holds, on its
        place, by the same rule as reading: a path or link that ends outside the folder, or in
        the version control's folder, is refused, as is a file that is not text, too large to
        show, or one the computer does not let be written, with the reason. A file whose
        `modified` is no longer `base` is not written: the refusal's data holds its newer
        `modified`."""
        return await written(sessions, params)
