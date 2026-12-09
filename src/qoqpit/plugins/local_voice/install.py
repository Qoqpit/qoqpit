"""The local voice's own Python, apart from Qoqpit's and from its data: installed with uv in
a folder of the user's cache, as the Ona cockpit installs its local voice.

It is built in `venv.new` beside the one in use, PyTorch and torchaudio for the processor
alone first (from PyTorch's own index, since PyPI's bring about 4 GB for graphics cards), then the
models' packages, and it takes the place of `venv` only once it imports them. The models'
weights are downloaded on their first use, into `huggingface` in the same folder.
"""

import shutil
import subprocess
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

import anyio
import anyio.to_thread

from qoqpit.plugin_api import find_program, run_process

TORCH_INDEX = "https://download.pytorch.org/whl/cpu"
PACKAGES = (
    "transformers[audio] @ git+https://github.com/huggingface/transformers",
    "wilga==0.2.0",
    "av",
    "numpy",
)
"""Transformers from its main branch, which reads Cohere Transcribe 2; Wilga 0.2.0, the
last under Apache-2.0."""
TORCH = ("torch", "torchaudio")
"""PyTorch and its audio library from the CPU index, together: a torchaudio from PyPI does not
load beside the CPU PyTorch, and Cohere Transcribe 2 imports it."""
PYTHON = "3.12"
CHECK = "import torch, torchaudio, transformers, wilga, av, numpy"
RECIPE = "\n".join((f"{' '.join(TORCH)} (cpu)", *PACKAGES, f"python {PYTHON}"))
"""What `venv` was made from, kept in it: a voice made from another is installed again."""
MARK = "qoqpit-recipe"
LOG_LIMIT = 64 * 1024
"""The bytes of the last install's output kept in `install.log`."""


def home(environment: Mapping[str, str]) -> Path:
    """The local voice's folder: `QOQPIT_VOICE_HOME`, else `qoqpit-voice` in the user's
    cache."""
    chosen = environment.get("QOQPIT_VOICE_HOME")
    if chosen:
        return Path(chosen).expanduser()
    cache = environment.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    return Path(cache).expanduser() / "qoqpit-voice"


class InstallError(Exception):
    """The install failed; the message says at which step and why."""


@dataclass(frozen=True)
class Folder:
    root: Path

    @property
    def python(self) -> Path:
        return self.root / "venv" / "bin" / "python"

    @property
    def models(self) -> Path:
        return self.root / "huggingface"

    def installed(self) -> bool:
        mark = self.root / "venv" / MARK
        return self.python.exists() and mark.exists() and mark.read_text() == RECIPE

    def environment(self, base: Mapping[str, str]) -> dict[str, str]:
        """What the voice's Python runs with: the person's paths, and every download and
        cache in this folder."""
        kept = {name: base[name] for name in ("PATH", "HOME", "LANG", "TMPDIR") if name in base}
        return kept | {
            "UV_CACHE_DIR": str(self.root / "uv-cache"),
            "UV_PYTHON_INSTALL_DIR": str(self.root / "python"),
            "HF_HOME": str(self.models),
            "HF_HUB_DISABLE_TELEMETRY": "1",
        }


def steps(uv: str, new: Path) -> Sequence[tuple[str, list[str]]]:
    python = str(new / "bin" / "python")
    install = [uv, "pip", "install", "--python", python]
    return (
        ("make its Python", [uv, "venv", "--python", PYTHON, str(new)]),
        ("install PyTorch", [*install, "--index-url", TORCH_INDEX, *TORCH]),
        ("install the models' packages", [*install, *PACKAGES]),
        ("import them", [python, "-c", CHECK]),
    )


async def install(folder: Folder, base: Mapping[str, str]) -> None:
    """Build the voice's Python in `venv.new` and move it into `venv` once it imports its
    packages; raise `InstallError` with the step that failed."""
    uv = await find_program("uv", base.get("PATH"))
    if uv is None or uv.problem is not None:
        raise InstallError("it needs uv, which is not on the PATH")
    new = folder.root / "venv.new"
    await anyio.to_thread.run_sync(_clear, folder.root, new)
    output = bytearray()
    environment = folder.environment(base)
    for doing, command in steps(str(uv.path), new):
        done = await run_process(
            command, stdin=subprocess.DEVNULL, stderr=subprocess.STDOUT, env=environment
        )
        output += done.stdout
        del output[:-LOG_LIMIT]
        await anyio.to_thread.run_sync(_log, folder.root, bytes(output))
        if done.returncode != 0:
            last = done.stdout.decode(errors="replace").strip().splitlines()[-1:] or ["no output"]
            raise InstallError(f"it could not {doing}: {last[0][:300]}")
    await anyio.to_thread.run_sync(_replace, folder.root, new)


def _clear(root: Path, new: Path) -> None:
    root.mkdir(parents=True, exist_ok=True)
    if new.exists():
        shutil.rmtree(new)


def _log(root: Path, output: bytes) -> None:
    (root / "install.log").write_bytes(output)


def _replace(root: Path, new: Path) -> None:
    (new / MARK).write_text(RECIPE)
    current, old = root / "venv", root / "venv.old"
    if old.exists():
        shutil.rmtree(old)
    if current.exists():
        current.rename(old)
    new.rename(current)
    if old.exists():
        shutil.rmtree(old)
