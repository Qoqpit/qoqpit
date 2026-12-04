"""Plugin folders for tests: the guide's examples, and folders written on the spot."""

import re
from pathlib import Path

GUIDE = Path(__file__).parents[1] / "docs" / "plugins.md"
HARNESS_GUIDE = GUIDE.with_name("harnesses.md")
NAMED_BLOCK = re.compile(r"^```\w+ (\S+)\n(.*?)^```$", re.MULTILINE | re.DOTALL)


def write_guide_examples(plugins: Path, guide: Path = GUIDE) -> list[str]:
    """Write every code block of a guide that names a file; return the folders."""
    folders = []
    for name, text in NAMED_BLOCK.findall(guide.read_text()):
        path = plugins / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        folders.append(Path(name).parts[0])
    return sorted(set(folders))


def write_plugin(plugins: Path, folder: str, files: dict[str, str]) -> Path:
    for name, text in files.items():
        path = plugins / folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    return plugins / folder


def manifest(id: str, **lines: str) -> str:
    text = f'id = "{id}"\nname = "{id.title()}"\nversion = "1.0"\napi = "v1"\n'
    return text + "".join(f"{key} = {value}\n" for key, value in lines.items())
