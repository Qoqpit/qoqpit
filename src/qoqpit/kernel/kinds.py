"""Kinds of contribution: what plugins add to the kernel, each kind behind its contract."""

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class Kind[T]:
    """One kind of contribution.

    `name` is the kind's key under `contributes` in a manifest. `interface` is its
    contract, a runtime-checkable protocol. `from_file` reads a declarative
    contribution from a file, and `from_entry` one written in the manifest itself, given
    the folder of the plugin's static files (None when it has none), for kinds that
    have them.
    """

    name: str
    interface: type
    id_of: Callable[[T], str]
    from_file: Callable[[Path], T] | None = None
    from_entry: Callable[[dict[str, Any], Path | None], T] | None = None


@dataclass(frozen=True)
class Contribution[T]:
    plugin: str
    implementation: T


@dataclass
class Contributions:
    """Every contribution of the enabled plugins, by kind and id."""

    _kinds: dict[str, dict[str, Contribution[Any]]] = field(default_factory=dict)
    _listeners: dict[str, list[Callable[[str], object]]] = field(default_factory=dict)

    def listen(self, kind: Kind[Any], changed: Callable[[str], object]) -> None:
        """Call `changed` with the id of each contribution of `kind` added or withdrawn."""
        self._listeners.setdefault(kind.name, []).append(changed)

    def _changed(self, kind: Kind[Any], id: str) -> None:
        for changed in self._listeners.get(kind.name, ()):
            changed(id)

    def add[T](self, kind: Kind[T], plugin: str, implementation: T) -> str:
        if not isinstance(implementation, kind.interface):
            raise TypeError(f"{implementation!r} does not follow the {kind.name} contract")
        id = kind.id_of(implementation)
        taken = self._kinds.setdefault(kind.name, {})
        if id in taken:
            raise ValueError(f"{kind.name} {id!r} is already given by {taken[id].plugin}")
        taken[id] = Contribution(plugin, implementation)
        self._changed(kind, id)
        return id

    def remove(self, kind: Kind[Any], id: str) -> None:
        if self._kinds.get(kind.name, {}).pop(id, None) is not None:
            self._changed(kind, id)

    def of[T](self, kind: Kind[T]) -> dict[str, Contribution[T]]:
        return dict(self._kinds.get(kind.name, {}))
