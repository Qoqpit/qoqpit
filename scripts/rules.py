"""The repository's own rules that no other tool checks.

- No module, Python or of the page, is longer than `max-module-lines` of
  `[tool.qoqpit.checks]`.
- A `# noqa`, `# type: ignore` or `# pragma: no cover` names its rule, where it has
  one, and gives a reason on the same line.
- A module under `remote` imports the standard library and that package only.
- A module under `plugins` imports nothing of Qoqpit but `plugin-api`. A plugin's
  module is loaded from its folder rather than imported, so import-linter does not
  see it.

Run from the repository root, or with the root as the one argument.
"""

import ast
import re
import sys
import tokenize
import tomllib
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

CHECKED = ("src", "tests", "scripts")
MODULES = {".py", ".js", ".mjs", ".ts", ".css", ".html"}

SUPPRESSION = re.compile(
    r"#\s*(?:"
    r"(?P<noqa>(?:ruff:\s*)?noqa)(?P<noqa_codes>:\s*[A-Z]+[0-9]+(?:[\s,]+[A-Z]+[0-9]+)*)?"
    r"|(?P<ignore>type:\s*ignore)(?P<ignore_codes>\[[^\]]*\])?"
    r"|(?P<pragma>pragma:\s*no\s*cover)"
    r")",
    re.IGNORECASE,
)
REASON = re.compile(r"[^\W\d_]{2,}")


def modules(root: Path) -> Iterator[Path]:
    for folder in CHECKED:
        yield from sorted(path for path in (root / folder).rglob("*") if path.suffix in MODULES)


def comments(path: Path) -> Iterator[tokenize.TokenInfo]:
    with path.open("rb") as source:
        for token in tokenize.tokenize(source.readline):
            if token.type == tokenize.COMMENT:
                yield token


def suppression_problem(comment: str) -> str | None:
    """What is wrong with a suppression in `comment`, or None when it has none or is right."""
    found = SUPPRESSION.search(comment)
    if found is None:
        return None
    if found["noqa"] and not found["noqa_codes"]:
        return "a noqa without a rule code"
    if found["ignore"] and not found["ignore_codes"]:
        return "a type: ignore without an error code"
    if not REASON.search(comment[found.end() :]):
        return "a suppression without a reason after it"
    return None


def module_name(path: Path, source_root: Path) -> list[str]:
    parts = list(path.relative_to(source_root).with_suffix("").parts)
    return parts[:-1] if parts[-1] == "__init__" else parts


def imported(
    tree: ast.Module, module: list[str], *, package: bool
) -> Iterator[tuple[int, str, bool]]:
    """Each resolved module name, with its line and whether the import is relative."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield node.lineno, alias.name, False
        elif isinstance(node, ast.ImportFrom):
            if node.level == 0:
                yield node.lineno, node.module or "", False
                continue
            base = module if package else module[:-1]
            base = base[: len(base) - node.level + 1] if node.level > 1 else base
            yield node.lineno, ".".join([*base, *([node.module] if node.module else [])]), True


def import_problems(
    root: Path, folder: Path, allowed: Callable[[str], bool], rule: str, *, plugin: bool = False
) -> Iterator[str]:
    source = root / "src"
    for path in sorted(folder.rglob("*.py")):
        module = module_name(path, source)
        own = ".".join((*folder.relative_to(source).parts, path.relative_to(folder).parts[0]))
        tree = ast.parse(path.read_bytes(), str(path))
        for line, name, relative in imported(tree, module, package=path.name == "__init__.py"):
            if not (within(name, own) if plugin and relative else allowed(name)):
                yield f"{path.relative_to(root)}:{line}: imports {name}, but {rule}\n"


def within(name: str, package: str) -> bool:
    return name == package or name.startswith(f"{package}.")


def remote_problems(root: Path, remote: Path) -> Iterator[str]:
    own = ".".join(module_name(remote, root / "src"))
    return import_problems(
        root,
        remote,
        lambda name: within(name, own) or name.split(".")[0] in sys.stdlib_module_names,
        "code for another machine imports the standard library only",
    )


def plugin_problems(root: Path, plugins: Path, plugin_api: str) -> Iterator[str]:
    first_party = module_name(plugins, root / "src")[0]
    return import_problems(
        root,
        plugins,
        lambda name: within(name, plugin_api) or not within(name, first_party),
        f"a plugin imports nothing of {first_party} but {plugin_api}",
        plugin=True,
    )


def problems(root: Path) -> Iterator[str]:
    settings: dict[str, Any] = tomllib.loads((root / "pyproject.toml").read_text())
    checks = settings["tool"]["qoqpit"]["checks"]
    limit: int = checks["max-module-lines"]
    for path in modules(root):
        location = path.relative_to(root)
        lines = len(path.read_bytes().splitlines())
        if lines > limit:
            yield f"{location}: {lines} lines, more than the {limit} a module may have\n"
        if path.suffix != ".py":
            continue
        for token in comments(path):
            problem = suppression_problem(token.string)
            if problem:
                yield f"{location}:{token.start[0]}: {problem}: {token.string}\n"
    yield from remote_problems(root, root / checks["remote"])
    yield from plugin_problems(root, root / checks["plugins"], checks["plugin-api"])


def main(argv: list[str]) -> int:
    root = Path(argv[0]) if argv else Path.cwd()
    found = "".join(problems(root))
    sys.stdout.write(found)
    return 1 if found else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
