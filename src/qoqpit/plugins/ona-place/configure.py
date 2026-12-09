"""Read the dedicated Ona context without loading secrets into Qoqpit."""

import os
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError

from qoqpit.plugin_api import ItemField, LifecycleError, Plugin, Setting, SettingList

ID = r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}"
CONFIG = Setting(
    name="config",
    value_type=str,
    default="",
    label="Ona configuration",
    description="Path to a dedicated Ona CLI config. Applies on restart.",
    section="Account",
    order=1,
)
CONTEXT = Setting(
    name="context",
    value_type=str,
    default="",
    label="Ona context",
    description="Context in the dedicated config. Applies on restart.",
    section="Account",
    order=1,
)
HOST = Setting(
    name="kernelMachineId",
    value_type=str,
    default="",
    label="Kernel's Ona environment ID",
    description="Set this on Ona if the kernel cannot identify it. Applies on restart.",
    section="Account",
    order=1,
)
MANUAL = Setting(
    name="environmentIds",
    value_type=str,
    default="[]",
    label="Additional Ona environment IDs",
    description="Environments of the account to include as places.",
    section="Environments",
    order=2,
    items=SettingList(
        item="environment",
        fields=(
            ItemField(
                name="id",
                label="Environment ID",
                example="0190c2a4-7b1e-7c3d-9f00-1a2b3c4d5e6f",
            ),
        ),
        shape="strings",
        place="ona-{id}",
    ),
)
RUNNING_LIMIT = Setting(
    name="runningLimit",
    value_type=int,
    default=0,
    label="Ona running limit",
    description="Maximum running environments for this account. Zero uses Ona's reported limit.",
    minimum=0,
    section="Limits",
    order=3,
)
TOTAL_LIMIT = Setting(
    name="totalLimit",
    value_type=int,
    default=0,
    label="Ona total limit",
    description="Maximum environments for this account, including stopped ones. "
    "Zero uses Ona's reported limit.",
    minimum=0,
    section="Limits",
    order=3,
)


def manual_ids(value: str) -> set[str]:
    try:
        return set(
            TypeAdapter(list[Annotated[str, Field(pattern=rf"^{ID}$")]]).validate_json(value)
        )
    except ValidationError:
        raise LifecycleError(
            "Set additional Ona environment IDs to a JSON list of UUIDs."
        ) from None


class Options(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source: str = Field(default="", pattern=rf"^(https://[^\s]+|{ID})?$")
    class_id: str = Field(default="", alias="classId", pattern=r"^[a-zA-Z0-9_-]*$")


def create_arguments(raw: Mapping[str, object]) -> list[str]:
    try:
        options = Options.model_validate(raw)
    except ValidationError:
        raise LifecycleError("Ona accepts source (HTTPS URL or project ID) and classId") from None
    return [
        options.source or "from-scratch",
        *([f"--class-id={options.class_id}"] if options.class_id else []),
    ]


def configure(
    plugin: Plugin,
) -> tuple[tuple[str, ...], dict[str, str], str | None, bool, int, int] | None:
    config = plugin.value(plugin.setting(CONFIG))
    context = plugin.value(plugin.setting(CONTEXT))
    host = plugin.value(plugin.setting(HOST))
    running = plugin.value(plugin.setting(RUNNING_LIMIT))
    total = plugin.value(plugin.setting(TOTAL_LIMIT))
    if not config:
        return None
    data = plugin.data
    path = Path(config).expanduser().resolve()
    if (
        data is None
        or not context
        or not path.is_file()
        or path
        in {
            (Path.home() / ".ona/configuration.yaml").resolve(),
            (Path.home() / ".gitpod/configuration.yaml").resolve(),
        }
    ):
        raise ValueError(
            "Ona needs an existing dedicated configuration file and an explicit context"
        )
    platform = os.environ.get("ONA_ENVIRONMENT_ID") or os.environ.get("GITPOD_ENVIRONMENT_ID")
    if (host and not re.fullmatch(ID, host)) or (platform and host and platform != host):
        raise ValueError(
            "the configured kernel Ona environment ID is invalid or disagrees with the host"
        )
    own = platform or host or None
    if own and not re.fullmatch(ID, own):
        raise ValueError("the kernel's Ona environment ID is invalid")
    unknown = own is None and any(key in os.environ for key in ("GITPOD_API_URL", "ONA_API_URL"))
    environment = {
        key: value
        for key, value in os.environ.items()
        if key in {"HOME", "PATH", "LANG", "TERM", "SSL_CERT_FILE"}
    }
    return (
        ("ona", "--config", str(path), "--context", context),
        environment,
        own,
        unknown,
        running,
        total,
    )
