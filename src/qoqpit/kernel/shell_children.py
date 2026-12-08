"""What still runs in a plain terminal's shell: the programs its shell started.

The place runs `CHILDREN` with the shell's process id; it prints one program's name a line
and nothing for an idle shell. It reads `/proc` where there is one and asks `ps` elsewhere,
so a remote place needs only Python. A reading that fails says nothing (None), and whoever
asks then treats the shell as busy.
"""

from collections.abc import Sequence

from qoqpit.kernel.places import Place, PlaceError

TIME_LIMIT = 5.0

# Run on the place with the shell's process id as its one argument.
CHILDREN = """
import os, subprocess, sys
shell = sys.argv[1]
names = []
if os.path.isdir("/proc/self"):
    for pid in os.listdir("/proc"):
        if not pid.isdigit():
            continue
        try:
            with open(f"/proc/{pid}/stat") as stat:
                text = stat.read()
        except OSError:
            continue
        name, _, rest = text[text.index("(") + 1:].rpartition(")")
        if rest.split()[1] == shell:
            names.append(name)
else:
    listing = subprocess.run(["ps", "-A", "-o", "ppid=", "-o", "comm="],
                             capture_output=True, text=True, check=True).stdout
    for line in listing.splitlines():
        parent, _, name = line.strip().partition(" ")
        if parent == shell:
            names.append(os.path.basename(name.strip()))
print("\\n".join(sorted(names)))
"""


def command(pid: int) -> Sequence[str]:
    return ["python3", "-I", "-c", CHILDREN, str(pid)]


async def children(place: Place, pid: int) -> list[str] | None:
    """The names of the programs the process `pid` started in the place, or None when
    they could not be read."""
    try:
        result = await place.run(command(pid), TIME_LIMIT)
    except PlaceError:
        return None
    if result.exit_code != 0:
        return None
    return [line for line in result.stdout.decode(errors="replace").splitlines() if line]
