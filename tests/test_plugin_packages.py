import os
import py_compile
import sys
from pathlib import Path

import pytest

from qoqpit.kernel.api.table import METHOD_NOT_FOUND, RpcError
from qoqpit.kernel.core import Kernel
from tests.plugin_folders import manifest, write_plugin

pytestmark = pytest.mark.anyio

ENTRY = """\
from qoqpit.plugin_api import ApiModel, NoParams, Plugin

from . import helper

class Reading(ApiModel):
    value: str
    sibling: str

def setup(plugin: Plugin) -> None:
    @plugin.method("read")
    async def read(_params: NoParams) -> Reading:
        return Reading(value=helper.VALUE, sibling=helper.__name__)
"""


def write_reader(data: Path, id: str, value: str, *, entry: str = "plugin.py") -> Path:
    return write_plugin(
        data / "plugins",
        id,
        {
            "plugin.toml": manifest(id, module=f'"{entry}"'),
            entry: ENTRY,
            "helper.py": f"VALUE = {value!r}\n",
        },
    )


async def test_two_plugins_read_their_own_same_named_sibling(tmp_path: Path) -> None:
    write_reader(tmp_path, "own-reader", "left", entry="plugin-entry")
    write_reader(tmp_path, "ownreader", "right", entry="__init__.py")

    kernel = Kernel(tmp_path)
    await kernel.start()

    assert (await kernel.call("own-reader.read"))["value"] == "left"
    assert (await kernel.call("ownreader.read"))["value"] == "right"


@pytest.mark.parametrize("separate_kernels", [False, True])
async def test_reenabling_reads_changed_source_and_keeps_the_other_package(
    tmp_path: Path, *, separate_kernels: bool
) -> None:
    data = tmp_path / "main"
    other_data = tmp_path / "other" if separate_kernels else data
    other_id = "reader" if separate_kernels else "neighbor"
    changed = write_reader(data, "reader", "old") / "helper.py"
    write_reader(other_data, other_id, "neighbor")
    py_compile.compile(
        str(changed), doraise=True, invalidation_mode=py_compile.PycInvalidationMode.TIMESTAMP
    )
    saved = changed.stat()
    kernel = Kernel(data)
    await kernel.start()
    other = Kernel(other_data) if separate_kernels else kernel
    await other.start()
    before = await kernel.call("reader.read")
    neighbor = await other.call(f"{other_id}.read")
    neighbor_module = sys.modules[neighbor["sibling"]]
    assert before["value"] == "old"
    assert neighbor["value"] == "neighbor"

    await kernel.call("kernel.plugins.disable", {"id": "reader"})
    package = before["sibling"].rpartition(".")[0]
    assert all(name != package and not name.startswith(f"{package}.") for name in sys.modules)
    with pytest.raises(RpcError) as error:
        await kernel.call("reader.read")
    assert error.value.code == METHOD_NOT_FOUND
    assert await other.call(f"{other_id}.read") == neighbor

    changed.write_text("VALUE = 'new'\n")
    os.utime(changed, ns=(saved.st_atime_ns, saved.st_mtime_ns))
    assert (await kernel.call("kernel.plugins.enable", {"id": "reader"}))["state"] == "enabled"
    assert (await kernel.call("reader.read"))["value"] == "new"
    assert await other.call(f"{other_id}.read") == neighbor
    assert sys.modules[neighbor["sibling"]] is neighbor_module
