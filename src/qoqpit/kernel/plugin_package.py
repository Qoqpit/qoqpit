"""Python modules owned by one activation of a plugin."""

import sys
from collections.abc import Sequence
from importlib import invalidate_caches
from importlib.abc import MetaPathFinder
from importlib.machinery import ModuleSpec, PathFinder, SourceFileLoader
from importlib.util import module_from_spec
from itertools import count
from pathlib import Path
from types import CodeType, ModuleType

_activations = count()
_PREFIX = "_qoqpit_plugin_"


def require_plugin_file(folder: Path, path: Path) -> Path:
    """Return a file inside the plugin folder, following symlinks."""
    if not path.resolve().is_relative_to(folder.resolve()):
        raise ValueError(f"{path} leads outside the plugin folder")
    if not path.is_file():
        raise ValueError(f"{path} is not a file")
    return path


class _PluginSource(SourceFileLoader):
    def get_code(self, fullname: str) -> CodeType:
        # A same-size edit within the same timestamp tick can leave valid-looking bytecode.
        path = self.get_filename(fullname)
        return compile(self.get_data(path), path, "exec", dont_inherit=True)


class _PluginImports(MetaPathFinder):
    def find_spec(
        self, fullname: str, path: Sequence[str] | None, target: ModuleType | None = None
    ) -> ModuleSpec | None:
        if path is None or not fullname.startswith(_PREFIX):
            return None
        spec = PathFinder.find_spec(fullname, path, target)
        if spec is not None and isinstance(spec.loader, SourceFileLoader):
            spec.loader = _PluginSource(fullname, spec.loader.path)
        return spec


sys.meta_path.insert(0, _PluginImports())


class PluginPackage:
    def __init__(self, id: str) -> None:
        # An ID can be enabled in more than one kernel in the same interpreter.
        self.name = f"{_PREFIX}{next(_activations)}_{id.replace('-', '_')}"

    def load(self, code: CodeType) -> ModuleType:
        invalidate_caches()
        filename = code.co_filename
        path = Path(filename)
        directory = str(path.parent.resolve())
        if path.name == "__init__.py":
            spec = ModuleSpec(self.name, SourceFileLoader(self.name, filename), is_package=True)
            spec.submodule_search_locations = [directory]
        else:
            package = ModuleSpec(self.name, loader=None, is_package=True)
            package.submodule_search_locations = [directory]
            sys.modules[self.name] = module_from_spec(package)
            entry = path.stem if path.suffix == ".py" and path.stem.isidentifier() else "<entry>"
            name = f"{self.name}.{entry}"
            spec = ModuleSpec(name, SourceFileLoader(name, filename))
        spec.origin = filename
        spec.has_location = True
        module = module_from_spec(spec)
        sys.modules[spec.name] = module
        parent, _, entry = spec.name.rpartition(".")
        if parent:
            setattr(sys.modules[parent], entry, module)
        exec(code, module.__dict__)  # noqa: S102 - the plugin's prepared entry file
        return module

    def unload(self) -> None:
        prefix = f"{self.name}."
        for name in tuple(sys.modules):
            if name == self.name or name.startswith(prefix):
                sys.modules.pop(name, None)
