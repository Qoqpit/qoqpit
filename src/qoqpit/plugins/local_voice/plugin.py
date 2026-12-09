"""The Local voice engine of Settings → Voice: speech on this computer's processor, with no
key and no service, in a Python of its own under the user's cache (engine.py)."""

import os

from qoqpit.plugin_api import VOICE_ENGINES, Plugin

from .engine import LocalVoice
from .install import Folder, home


async def setup(plugin: Plugin) -> None:
    base = dict(os.environ)
    engine = LocalVoice(Folder(home(base)), base)
    plugin.contribute(VOICE_ENGINES, engine)
    plugin.run(engine.run)
    plugin.on_close(engine.stop)
