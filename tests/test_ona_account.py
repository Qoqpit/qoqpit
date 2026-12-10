"""The account part of Ona's settings: the configurations found for Qoqpit, never the
person's own sign-in, the contexts read by name alone, the kernel's environment named, a
check in plain words, and a change that takes effect without a restart."""

import json
import runpy
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

import pytest

from qoqpit.kernel.place_lifecycle import LIFECYCLE_PROVIDERS
from tests.ona_place import OWN, PROVIDER, configured, remote_computer
from tests.ssh_place import Computer

if TYPE_CHECKING:
    from collections.abc import Callable

pytestmark = pytest.mark.anyio
remote = pytest.fixture(remote_computer)
FOLDER = Path(__file__).parents[1] / "src" / "qoqpit" / "plugins" / "ona-place"
account = runpy.run_path(str(FOLDER / "account.py"))
found_configs = cast("Callable[[Path, Path | None], list[Path]]", account["found_configs"])
read_contexts = cast("Callable[[Path], tuple[list[str], str]]", account["read_contexts"])
FAKE = "test-only-not-a-token"
KEPT = f"""# Qoqpit's own
activeContext: "dashboard"
autoupdate: false
contexts:
  dashboard:
    host: https://ona.invalid
    token: {FAKE}
  spare: {{host: https://ona.invalid, token: {FAKE}}}
other:
  nested: true
"""


def test_configurations_kept_for_qoqpit_are_found_and_the_own_sign_in_never(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home, data = tmp_path / "home", tmp_path / "data"
    monkeypatch.setenv("HOME", str(home))
    kept = home / ".local" / "state" / "qoqpit-ona" / "configuration.yaml"
    cockpit = home / ".dashboard" / "ona.yaml"
    for path in (kept, cockpit, home / ".ona" / "configuration.yaml", data / "configuration.yaml"):
        path.parent.mkdir(parents=True)
        path.write_text(KEPT)
    (home / ".empty").mkdir()
    (home / ".empty" / "ona.yaml").write_text("autoupdate: false\n")

    assert found_configs(home, data) == [data / "configuration.yaml", kept, cockpit]
    assert read_contexts(kept) == (["dashboard", "spare"], "dashboard")


async def test_the_account_names_the_kernel_environment_checks_ona_and_applies_at_once(
    tmp_path: Path, remote: Computer, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with configured(tmp_path / "ona", remote, monkeypatch) as ona:
        kernel = ona.kernel
        listed = await kernel.call(f"{PROVIDER}.environments")
        assert listed["values"][0] == {"value": "", "label": "Found by itself: Kernel"}
        assert {"value": OWN, "label": "Kernel"} in listed["values"]
        checked = await kernel.call(f"{PROVIDER}.check")
        assert checked == {"ok": True, "text": "Ona answers: signed in as Qoqpit test in Test."}

        kept = tmp_path / "kept.yaml"
        kept.write_text(KEPT)
        before = kernel.contributions.of(LIFECYCLE_PROVIDERS)[PROVIDER].implementation
        await kernel.settings.write(f"{PROVIDER}.config", value=str(kept))
        await kernel.settings.write(f"{PROVIDER}.context", value="")
        await kernel.plugins.restarted()
        after = kernel.contributions.of(LIFECYCLE_PROVIDERS)[PROVIDER].implementation
        assert after is not before
        contexts = await kernel.call(f"{PROVIDER}.contexts")
        assert [each["label"] for each in contexts["values"]] == [
            "Its active context: dashboard",
            "dashboard",
            "spare",
        ]
        assert FAKE not in json.dumps(contexts)
        base = cast("Any", after).cli.base
        assert base[base.index("--context") + 1] == "dashboard"

        await kernel.settings.write(f"{PROVIDER}.config", value="")
        await kernel.plugins.restarted()
        assert PROVIDER not in kernel.contributions.of(LIFECYCLE_PROVIDERS)
        off = await kernel.call(f"{PROVIDER}.check")
        assert off == {"ok": False, "text": "Choose an Ona configuration first."}
        unchosen = await kernel.call(f"{PROVIDER}.contexts")
        assert (unchosen["reason"], unchosen["unfinished"]) == (
            "Choose an Ona configuration first.",
            True,
        )
