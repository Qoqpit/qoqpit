"""How full a Claude Code conversation is, and the window it runs with, as the Ona cockpit
reads them (`claude_context`).

The tokens are those of the newest main reply's input (fresh, cache writes and cache reads), or
what the newest `compact_boundary` says a compaction left. The window is the auto-compact window
Claude Code was given: `CLAUDE_CODE_AUTO_COMPACT_WINDOW` in its environment, else
`--autocompact`, else the first settings scope that names one for the reply's model
(`modelSettings`, as `/autocompact` keeps it) or for every model (`autoCompactWindow`): managed,
`--settings`, local, project, user. `--autocompact` is only where a session starts: once its
transcript says `/autocompact` set the window after its process started, the settings say it.
Claude Code caps it at 200k under `CLAUDE_CODE_DISABLE_1M_CONTEXT` and compacts by itself 33k
below it. On `auto`, its default, Anthropic picks the window per model and session (on 2.1.339,
400k for a new session of a 1M model and 1M for a resumed one) and Claude Code writes it nowhere
outside its own screens, so the window is not known, and such a session shows instead the share
Claude Code itself gives its status line command (`status.py`), with the tokens it is of: from
2.1.336 on a share of the window it compacts by itself in, before that of the model's whole
context window. It gives none before the first reply nor after `/compact` until the next one,
and no window is ever worked out from it. With compaction turned off there is neither.
"""

import json
import re
from contextlib import suppress
from datetime import UTC, datetime
from typing import Any

import anyio

from qoqpit.plugin_api import Context, Place, PlaceError, ShareOf, Usage

STATUS = "status.json"
SHARE_OF_COMPACTION = (2, 1, 336)
"""The first version whose `used_percentage` is of the auto-compact window."""

VARIABLE = "CLAUDE_CODE_AUTO_COMPACT_WINDOW"
OFF = ("DISABLE_COMPACT", "DISABLE_AUTO_COMPACT")
NARROW = "CLAUDE_CODE_DISABLE_1M_CONTEXT"
AUTO, SMALLEST, NARROWED, WIDEST, BUFFER = 0, 100_000, 200_000, 1_000_000, 33_000
NEVER = -1
"""The window of a session that never compacts by itself."""
SCALE = {"": 1, "k": 1000, "m": WIDEST}
THOUSANDS = range(100, 1001)
"""A bare number `--autocompact` reads as thousands."""
REREAD = 15.0
"""Seconds a reading of the settings is kept."""
EARLIEST = datetime.min.replace(tzinfo=UTC)
WINDOW_SET = re.compile(r"<local-command-stdout>Auto-compact window\b.*? set to ")
"""What Claude Code says in its transcript once `/autocompact` has set the window."""
CLOUD = re.compile(r"^(?:[a-z]{2,6}\.)?anthropic\.|(?:-\d{8})?(?:-v\d+(?::\d+)?)?$")
READ = """
import json, os, sys
pid = sys.argv[1]
def text(path):
    try:
        with open(path, "rb") as source:
            return source.read().decode(errors="replace")
    except OSError:
        return ""
argv = [word for word in text(f"/proc/{pid}/cmdline").split("\\0") if word]
environment = dict(
    entry.partition("=")[::2] for entry in text(f"/proc/{pid}/environ").split("\\0") if "=" in entry
)
try:
    folder = os.readlink(f"/proc/{pid}/cwd")
except OSError:
    folder = ""
home = environment.get("HOME") or os.path.expanduser("~")
config = environment.get("CLAUDE_CONFIG_DIR") or os.path.join(home, ".claude")
given = [argv[at + 1] for at, word in enumerate(argv[:-1]) if word == "--settings"]
given += [word.partition("=")[2] for word in argv if word.startswith("--settings=")]
local = [os.path.join(folder, ".claude", name) for name in ("settings.local.json", "settings.json")]
scopes = [
    text("/etc/claude-code/managed-settings.json"),
    *(value if value.lstrip().startswith("{") else text(value) for value in given),
    *(text(path) for path in (local if folder else [])),
    text(os.path.join(config, "settings.json")),
]
names = sys.argv[2:]
kept = {name: environment[name] for name in names if name in environment}
try:
    ticks = int(text(f"/proc/{pid}/stat").rpartition(")")[2].split()[19])
    boot = next(int(line[6:]) for line in text("/proc/stat").splitlines() if line[:6] == "btime ")
    started = boot + ticks / os.sysconf("SC_CLK_TCK")
except (ValueError, IndexError, StopIteration, OSError):
    started = None
print(json.dumps({"argv": argv, "environment": kept, "settings": scopes, "started": started}))
"""


def count(value: object) -> int | None:
    return value if type(value) is int and value >= 0 else None


def size(value: object, *, thousands: bool) -> int | None:
    """A window as Claude Code reads it, at least 100k; AUTO for `auto`; None when unusable."""
    if type(value) is int:
        return max(SMALLEST, value) if value > 0 else None
    text = value.strip().lower() if isinstance(value, str) else ""
    if text == "auto":
        return AUTO
    if (found := re.fullmatch(r"(\d+(?:\.\d+)?)([km]?)", text)) is None:
        return None
    number = float(found[1]) * SCALE[found[2]]
    if thousands and not found[2] and int(number) in THOUSANDS:
        number *= 1000
    return max(SMALLEST, int(number)) if number > 0 else None


def bare(model: str) -> str:
    return CLOUD.sub("", model.removesuffix("[1m]"))


def by_scope(scopes: list[dict[str, Any]], model: str) -> int | None:
    for scope in scopes:
        models = scope.get("modelSettings")
        for key, value in (models if isinstance(models, dict) else {}).items():
            named = isinstance(value, dict) and "autoCompactWindow" in value
            if named and bare(key) == bare(model):
                return size(value["autoCompactWindow"], thousands=False)
        if "autoCompactWindow" in scope:
            return size(scope["autoCompactWindow"], thousands=False)
    return None


def given(argv: list[str]) -> int | None:
    for at, word in enumerate(argv):
        if word == "--autocompact" and at + 1 < len(argv):
            return size(argv[at + 1], thousands=True)
        if word.startswith("--autocompact="):
            return size(word.partition("=")[2], thousands=True)
    return None


def window(found: dict[str, Any], model: str, set_at: datetime | None = None) -> int | None:
    """The auto-compact window Claude Code runs with, from what `READ` found and when its
    transcript last said `/autocompact` set it (`set_at`); None on `auto`, NEVER with
    compaction off."""
    scopes = []
    for text in found.get("settings") or []:
        with suppress(ValueError, TypeError):
            if isinstance(scope := json.loads(text), dict):
                scopes.append(scope)
    environment = dict(found.get("environment") or {})
    for scope in reversed(scopes):
        if isinstance(set_there := scope.get("env"), dict):
            environment |= {name: str(value) for name, value in set_there.items()}

    def on(name: str) -> bool:
        return environment.get(name, "").strip().lower() not in ("", "0", "false")

    if any(map(on, OFF)):
        return NEVER
    chosen = size(environment.get(VARIABLE), thousands=False) if VARIABLE in environment else None
    begun = found.get("started")
    since = set_at is not None and isinstance(begun, int | float) and set_at.timestamp() >= begun
    if chosen is None and not since:
        chosen = given([str(word) for word in found.get("argv") or []])
    if chosen is None:
        chosen = by_scope(scopes, model)
    return min(chosen, NARROWED if on(NARROW) else WIDEST) if chosen else None


class Measure:
    """What one Claude Code session's transcript and settings say of its context."""

    def __init__(self, place: Place, terminal: str, folder: str) -> None:
        self.place, self.terminal, self.status = place, terminal, f"{folder}/{STATUS}"
        self.compacted: tuple[datetime, int | None] | None = None
        self.read: tuple[str, float, int | None] | None = None
        self.set_at: datetime | None = None
        """When the transcript last said `/autocompact` set the window, by the page or typed."""

    def take(self, entry: dict[str, Any], at: datetime) -> None:
        """Note a compaction's boundary and a window set in the main conversation."""
        message = entry.get("message") if entry.get("type") == "user" else None
        content = message.get("content") if isinstance(message, dict) else None
        if isinstance(content, str) and not entry.get("isSidechain") and WINDOW_SET.search(content):
            self.set_at, self.read = at, None
        if entry.get("type") == "system" and entry.get("subtype") == "compact_boundary":
            facts = entry.get("compactMetadata")
            if not entry.get("isSidechain"):
                left = count(facts.get("postTokens")) if isinstance(facts, dict) else None
                self.compacted = (at, left)

    async def context(self, replies: dict[str, Usage]) -> Context | None:
        main = [reply for reply in replies.values() if not reply.is_subagent]
        newest = max(main, key=lambda reply: reply.at or EARLIEST, default=None)
        compacted = self.compacted
        if newest is None and compacted is None:
            return None
        used = None if newest is None else newest.input
        if compacted is not None and (newest is None or (newest.at or EARLIEST) <= compacted[0]):
            used = compacted[1]
        runs = None if newest is None else await self.window(newest.model)
        if runs == NEVER:
            return Context(used, None)
        share, share_of, tokens = await self.share()
        if runs is None:
            shown = tokens if share is not None else used
            return Context(shown, None, share=share, share_of=share_of)
        return Context(used, runs, runs - BUFFER, share, share_of)

    async def share(self) -> tuple[float | None, ShareOf | None, int | None]:
        """The share Claude Code last gave its status line, what it is of, and its tokens."""
        with suppress(PlaceError, OSError, ValueError, LookupError, AttributeError, TypeError):
            kept = json.loads(await self.place.read_file(self.status))
            figures, version = kept["context"], str(kept["version"])
            share, tokens = figures.get("used_percentage"), count(figures.get("total_input_tokens"))
            known = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)\b.*", version)
            if type(share) in (int, float) and share >= 0 and tokens and known:
                newer = tuple(map(int, known.groups())) >= SHARE_OF_COMPACTION
                return float(share), "compaction" if newer else "window", tokens
        return None, None, None

    def forget(self) -> None:
        """Read the settings again next time, since the window was changed."""
        self.read = None

    async def window(self, model: str) -> int | None:
        now, read = anyio.current_time(), self.read
        if read is None or read[0] != model or now - read[1] >= REREAD:
            found = await self.found()
            if found is None:
                return None if read is None or read[0] != model else read[2]
            self.read = read = (model, now, window(found, model, self.set_at))
        return read[2]

    async def found(self) -> dict[str, Any] | None:
        with suppress(PlaceError, OSError, ValueError):
            terminals = await self.place.terminals()
            pid = next((each.pid for each in terminals if each.name == self.terminal), None)
            if pid is not None:
                names = [VARIABLE, *OFF, NARROW]
                result = await self.place.run(["python3", "-I", "-c", READ, str(pid), *names], 5)
                if result.exit_code == 0 and not result.timed_out:
                    found = json.loads(result.stdout)
                    return found if isinstance(found, dict) else None
        return None
