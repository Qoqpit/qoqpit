"""Computers reached through aliases in the person's SSH configuration."""

from functools import partial
from typing import Annotated

import anyio
from pydantic import StringConstraints, TypeAdapter

from qoqpit.plugin_api import (
    PLACES,
    SSH_OPTIONS,
    ApiModel,
    Plugin,
    Setting,
    SshEndpoint,
    SshPlace,
    ssh_identity,
    ssh_worker,
)

HOSTS = Setting(
    name="hosts",
    value_type=str,
    default="[]",
    label="SSH places",
    description='JSON list of {"id", "name", "host", optional "folder"}. Applies on restart '
    "or after disabling and enabling SSH places.",
)


class Host(ApiModel):
    id: Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9-]{0,62}$")]
    name: Annotated[str, StringConstraints(pattern=r"^[^\n\r]*\S[^\n\r]*$", max_length=200)]
    host: Annotated[str, StringConstraints(pattern=r"^[a-zA-Z0-9_][a-zA-Z0-9_.-]*$")]
    folder: str | None = None


async def setup(plugin: Plugin) -> None:
    setting = plugin.setting(HOSTS)
    hosts = TypeAdapter(list[Host]).validate_json(plugin.value(setting))
    if len({host.id for host in hosts}) != len(hosts):
        raise ValueError("SSH place IDs must be unique")
    if not hosts:
        return
    source = await ssh_worker()
    key = await anyio.to_thread.run_sync(partial(ssh_identity, plugin.data))
    for host in hosts:
        endpoint = SshEndpoint(
            f"ssh-{host.id}",
            host.name,
            f"{key}:{host.id}:{host.host}",
            ("ssh", *SSH_OPTIONS, "--", host.host),
            host.folder,
        )
        place = SshPlace(endpoint, source, plugin.place_changed)
        plugin.contribute(PLACES, place)
        plugin.on_close(place.close)
