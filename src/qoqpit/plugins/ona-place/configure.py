"""Read the dedicated Ona context without loading secrets into Qoqpit."""

import os
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError

from qoqpit.plugin_api import ItemField, LifecycleError, Setting, SettingList

ID = r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}"
ACTIVE = re.compile(r"activeContext:\s*[\"']?([\w.@-]+)[\"']?\s*")
KEY = re.compile(r"\s*[\"']?([\w.@-]+)[\"']?:")
PERSONAL = (".ona/configuration.yaml", ".gitpod/configuration.yaml")
CONFIG = Setting(
    name="config",
    value_type=str,
    default="",
    label="Ona configuration",
    description="The Ona CLI configuration kept for Qoqpit alone, never your own sign-in.",
    section="Account",
    order=1,
    offered="configs",
    typed=True,
)
CONTEXT = Setting(
    name="context",
    value_type=str,
    default="",
    label="Ona context",
    description="The account and organization in that configuration that Qoqpit uses.",
    section="Account",
    order=1,
    offered="contexts",
    typed=True,
    checker="check",
)
HOST = Setting(
    name="kernelMachineId",
    value_type=str,
    default="",
    label="Kernel's Ona environment",
    description="The environment Qoqpit itself runs in, which it never stops or deletes.",
    section="Account",
    order=1,
    offered="environments",
    typed=True,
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


def personal(path: Path) -> bool:
    """Whether `path` is the person's own Ona or Gitpod sign-in, which Qoqpit never uses."""
    return path.resolve() in {(Path.home() / each).resolve() for each in PERSONAL}


def contexts(path: Path) -> tuple[list[str], str]:
    """The names of the contexts in an Ona CLI configuration and the active one's, read from
    its keys alone: no other value of the file is kept."""
    names: list[str] = []
    active, inside, indent = "", False, 0
    for line in path.read_text(errors="replace").splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        depth = len(line) - len(line.lstrip(" "))
        if depth == 0:
            inside, indent = line.rstrip() == "contexts:", 0
            if found := ACTIVE.fullmatch(line):
                active = found[1]
            continue
        indent = indent or depth
        found = KEY.match(line) if inside and depth == indent else None
        if found:
            names.append(found[1])
    return names, active


def configure(
    config: str, context: str, host: str
) -> tuple[tuple[str, ...], dict[str, str], str | None, bool] | None:
    """The Ona command, its environment, the kernel's own environment ID and whether it is
    unknown on Ona, from the account settings' values; None while no configuration is
    chosen. Raises ValueError with what to change."""
    if not config:
        return None
    path = Path(config).expanduser().resolve()
    if not path.is_file() or personal(path):
        raise ValueError("Choose an Ona configuration file kept for Qoqpit, not your own sign-in.")
    context = context or contexts(path)[1]
    if not context:
        raise ValueError("Choose an Ona context: the configuration names no active one.")
    platform = os.environ.get("ONA_ENVIRONMENT_ID") or os.environ.get("GITPOD_ENVIRONMENT_ID")
    if (host and not re.fullmatch(ID, host)) or (platform and host and platform != host):
        raise ValueError(
            "The kernel's Ona environment typed under Advanced is not an environment ID, or "
            "differs from the one Ona gives this computer."
        )
    own = platform or host or None
    if own and not re.fullmatch(ID, own):
        raise ValueError("Ona gives this computer an environment ID that is not valid.")
    unknown = own is None and any(key in os.environ for key in ("GITPOD_API_URL", "ONA_API_URL"))
    environment = {
        key: value
        for key, value in os.environ.items()
        if key in {"HOME", "PATH", "LANG", "TERM", "SSL_CERT_FILE"}
    }
    return ("ona", "--config", str(path), "--context", context), environment, own, unknown
