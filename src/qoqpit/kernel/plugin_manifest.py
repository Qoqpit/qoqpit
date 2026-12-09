"""A plugin's manifest, `plugin.toml`: its id, name, version, the API it is written for,
what it contributes and where its code and static files are."""

from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from qoqpit.kernel.api.table import API_VERSION, NAMESPACE
from qoqpit.kernel.plugin_kinds import KINDS
from qoqpit.kernel.screens import SITE

RESERVED = {"kernel", "rpc"}


def _relative(path: str) -> str:
    if Path(path).is_absolute() or ".." in Path(path).parts:
        raise ValueError(f"{path!r} is not inside the plugin folder")
    return path


class KindContribution(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    files: list[str] = Field(default_factory=list)
    """Patterns of files in the plugin folder, read as contributions of this kind."""
    entries: list[dict[str, Any]] = Field(default_factory=list)
    """Contributions of this kind written in the manifest itself."""

    @field_validator("files")
    @classmethod
    def _inside(cls, files: list[str]) -> list[str]:
        return [_relative(pattern) for pattern in files]


class Manifest(BaseModel):
    """`plugin.toml`."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(pattern=NAMESPACE.pattern)
    name: str = Field(min_length=1)
    version: str = Field(min_length=1)
    api: str
    description: str = ""
    module: str | None = None
    """A Python file in the plugin folder whose `setup(plugin)` is called."""
    contributes: dict[str, KindContribution] = Field(default_factory=dict)
    """What the plugin gives, by kind; a module may only give the kinds named here."""
    static: str | None = None
    """A folder in the plugin folder whose files the kernel serves at /plugins/<id>/."""
    sites: list[str] = Field(default_factory=list)
    """Outside sites the plugin's screens may load from; a plugin that names any starts
    disabled until the person enables it."""

    @field_validator("id")
    @classmethod
    def _not_reserved(cls, id: str) -> str:
        if id in RESERVED:
            raise ValueError(f"{id!r} is reserved")
        return id

    @field_validator("api")
    @classmethod
    def _served(cls, api: str) -> str:
        if api != API_VERSION:
            raise ValueError(f"written for API {api}; this kernel serves {API_VERSION}")
        return api

    @field_validator("contributes")
    @classmethod
    def _known_kinds(cls, contributes: dict[str, KindContribution]) -> dict[str, Any]:
        unknown = sorted(contributes.keys() - KINDS.keys())
        if unknown:
            raise ValueError(f"unknown kinds {unknown}; known: {sorted(KINDS)}")
        for name, contribution in contributes.items():
            if contribution.files and KINDS[name].from_file is None:
                raise ValueError(f"{name} are not given by files")
            if contribution.entries and KINDS[name].from_entry is None:
                raise ValueError(f"{name} are not written in the manifest")
        return contributes

    @field_validator("static")
    @classmethod
    def _static_inside(cls, static: str | None) -> str | None:
        return None if static is None else _relative(static)

    @field_validator("sites")
    @classmethod
    def _sites(cls, sites: list[str]) -> list[str]:
        for site in sites:
            if not SITE.fullmatch(site):
                raise ValueError(f"{site!r} is not https://host or https://host:port")
        return sites

    @field_validator("module")
    @classmethod
    def _inside(cls, module: str | None) -> str | None:
        return None if module is None else _relative(module)
