"""The local place runs the common worker on this computer.

Terminals retain their socket and outlive the kernel. A person can attach with
`cd <data>/plugin-data/local-place && tmux -u -S tmux.sock attach -t =<name>`.
"""

from qoqpit.plugin_api import PLACES, LocalWorkerPlace, PlaceAbout, Plugin

ABOUT = PlaceAbout(kind="Kernel", icon="computer", detail="Where Qoqpit runs", own=True)


class KernelComputer(LocalWorkerPlace):
    about = ABOUT


def setup(plugin: Plugin) -> None:
    place = KernelComputer(plugin.data, plugin.place_changed)
    plugin.contribute(PLACES, place)
    plugin.on_close(place.close)
