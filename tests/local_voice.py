"""Stand-ins for what the local voice installs: a `uv` that makes a voice's Python in a
moment, holding its install while `hold` exists, and that Python, which passes its import
check unless `broken` exists and runs tests/voice_model_stand_in.py as the voice's server.
"""

import json
import sys
from dataclasses import dataclass
from pathlib import Path

from qoqpit.plugins.local_voice.install import MARK, RECIPE

STAND_IN = Path(__file__).with_name("voice_model_stand_in.py")


@dataclass(frozen=True)
class StandIns:
    bin: Path
    home: Path

    @property
    def hold(self) -> Path:
        return self.bin / "hold"

    @property
    def broken(self) -> Path:
        return self.bin / "broken"

    @property
    def python(self) -> Path:
        return self.home / "venv" / "bin" / "python"

    def install(self, recipe: str = RECIPE) -> None:
        """A voice's Python already installed, from `recipe`."""
        self.python.parent.mkdir(parents=True, exist_ok=True)
        self.python.write_bytes((self.bin / "python-stand-in").read_bytes())
        self.python.chmod(0o755)
        (self.home / "venv" / MARK).write_text(recipe)

    def log(self) -> list[dict[str, object]]:
        """What the stand-in server read and heard, from the voice's server.log."""
        written = self.home / "server.log"
        lines = written.read_text().splitlines() if written.exists() else []
        return [json.loads(line) for line in lines if line.startswith("{")]


def stand_ins(root: Path) -> StandIns:
    folder = root / "stand-in-bin"
    folder.mkdir(parents=True)
    python = folder / "python-stand-in"
    python.write_text(
        "#!/bin/sh\n"
        f'if [ "$1" = "-c" ]; then [ -e "{folder}/broken" ] && exit 1; exit 0; fi\n'
        f'exec "{sys.executable}" -I "{STAND_IN}" "$@"\n'
    )
    uv = folder / "uv"
    uv.write_text(
        "#!/bin/sh\n"
        f'while [ -e "{folder}/hold" ]; do sleep 0.1; done\n'
        'if [ "$1" = "venv" ]; then\n'
        '  mkdir -p "$4/bin"\n'
        f'  cp "{python}" "$4/bin/python"\n'
        "fi\n"
        'echo "uv stand-in: $1"\n'
    )
    for made in (python, uv):
        made.chmod(0o755)
    return StandIns(folder, root / "voice-home")
