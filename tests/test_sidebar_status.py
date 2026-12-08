"""What the sidebar shows besides the sessions: the figures and warnings of the disk, the
memory and the spending, worked out from plain numbers; the indicators the kernel lists,
as far as Settings shows them, with those of a plugin; the problems signed by Settings; and
the version of the page's files."""

import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import anyio
import pytest

from qoqpit.kernel import status_methods
from qoqpit.kernel.indicators import (
    INDICATORS,
    Indicator,
    disk_indicator,
    memory_indicator,
    period_start,
    spending_indicator,
)
from qoqpit.kernel.machine_figures import (
    DiskReading,
    MemoryReading,
    cgroup_memory,
    meminfo_memory,
    vm_stat_memory,
)
from qoqpit.kernel.places import PlaceState
from qoqpit.kernel.problems import backup_problems, page_version, place_problems
from qoqpit.kernel.usage import Reply, Spent
from qoqpit.testing.fake_harness import FakeHarness
from qoqpit.testing.places import FakePlace
from tests.plugin_folders import manifest, write_plugin
from tests.sessions import running

GB = 10**9
NOW = datetime(2026, 12, 8, 15, 30, tzinfo=UTC)


def test_the_disk_warns_when_nearly_full_or_nearly_out_of_room() -> None:
    roomy = disk_indicator(DiskReading(total=500 * GB, used=310 * GB, free=190 * GB))
    full = disk_indicator(DiskReading(total=500 * GB, used=460 * GB, free=40 * GB))
    small = disk_indicator(DiskReading(total=10 * GB, used=8_500_000_000, free=1_500_000_000))

    assert (roomy.value, roomy.share, roomy.level, roomy.meaning) == ("62%", 0.62, "normal", None)
    assert roomy.detail == (
        "The disk of the kernel's computer, where its data is kept: 310 GB used of 500 GB, "
        "190 GB free."
    )
    assert (full.value, full.level, full.meaning) == ("92%", "warning", "Nearly full, 40.0 GB free")
    assert (small.value, small.level, small.meaning) == (
        "85%",
        "warning",
        "Nearly full, 1.5 GB free",
    )


def test_the_memory_warns_when_nearly_all_is_in_use_and_names_a_container_s_limit() -> None:
    calm = memory_indicator(MemoryReading(total=16 * GB, available=10 * GB))
    tight = memory_indicator(MemoryReading(total=8 * GB, available=400_000_000, limited=True))

    assert (calm.value, calm.level, calm.meaning) == ("38%", "normal", None)
    assert calm.detail == (
        "The memory of the kernel's computer: 6.0 GB in use of 16.0 GB, 10.0 GB available."
    )
    assert (tight.value, tight.level) == ("95%", "warning")
    assert tight.meaning == "Nearly all in use, 400 MB left"
    assert tight.detail.startswith("The memory of the kernel's container: 7.6 GB in use")


def test_the_memory_is_read_from_a_container_s_limit_from_meminfo_or_from_vm_stat(
    tmp_path: Path,
) -> None:
    (tmp_path / "memory.max").write_text("4000000000\n")
    (tmp_path / "memory.current").write_text("3000000000\n")
    (tmp_path / "memory.stat").write_text("anon 2000000000\ninactive_file 1000000000\n")
    unlimited = tmp_path / "unlimited"
    unlimited.mkdir()
    for name, text in {"memory.max": "max\n", "memory.current": "5\n", "memory.stat": ""}.items():
        (unlimited / name).write_text(text)
    meminfo = "MemTotal:       16000000 kB\nMemFree:  100 kB\nMemAvailable:    4000000 kB\n"
    vm_stat = (
        "Mach Virtual Memory Statistics: (page size of 16384 bytes)\n"
        "Pages free:                               1000.\n"
        "Pages active:                             9000.\n"
        "Pages inactive:                           2000.\n"
        "Pages speculative:                         500.\n"
    )

    assert cgroup_memory(tmp_path) == MemoryReading(4 * GB, 2 * GB, limited=True)
    assert cgroup_memory(unlimited) is None
    assert cgroup_memory(tmp_path / "missing") is None
    assert meminfo_memory(meminfo) == MemoryReading(16_384_000_000, 4_096_000_000)
    assert meminfo_memory("MemTotal: 1 kB\n") is None
    assert vm_stat_memory(32 * GB, vm_stat) == MemoryReading(32 * GB, 3500 * 16384)


def test_the_spending_period_begins_at_midnight_a_week_or_a_month_ago_or_never() -> None:
    assert period_start("day", NOW) == datetime(2026, 12, 8, tzinfo=UTC)
    assert period_start("week", NOW) == NOW - timedelta(days=7)
    assert period_start("month", NOW) == NOW - timedelta(days=30)
    assert period_start("all", NOW) is None


def test_the_spending_names_its_period_its_tokens_and_the_models_without_a_price() -> None:
    today = spending_indicator(Spent(cost=4.2, tokens=1234567, sessions=3, unpriced=[]), "day")
    ever = spending_indicator(
        Spent(cost=12345.6, tokens=10, sessions=1, unpriced=["house-model"]), "all"
    )

    assert (today.label, today.value, today.share, today.level) == (
        "Spent · Today",
        "$4.20",
        None,
        "normal",
    )
    assert today.detail == (
        "What the sessions cost today, an estimate at list prices from the tokens the kernel "
        "counts: $4.20 for 1,234,567 tokens in 3 sessions."
    )
    assert (ever.label, ever.value) == ("Spent · In all", "$12,346")
    assert ever.detail.endswith("in 1 session. Left out for want of a price: house-model.")


def reply(model: str, output: int, at: datetime) -> Reply:
    return Reply(model=model, fresh_input=1000, cache_write=0, cache_read=0, output=output, at=at)


class Waiting:
    """A plugin's source: one that gives its indicator, or fails, or never answers."""

    def __init__(self, id: str, how: str) -> None:
        self.id, self.how = id, how

    async def indicator(self) -> Indicator | None:
        if self.how == "fails":
            raise RuntimeError("the queue is gone")
        if self.how == "hangs":
            await anyio.sleep_forever()
        return Indicator(id=self.id, label="Queue", value="3", detail="3 jobs wait.")


async def listed(kernel: Any) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = (await kernel.call("kernel.indicators.list"))["indicators"]
    return found


@pytest.mark.anyio
async def test_the_kernel_lists_what_settings_shows_then_the_plugins_leaving_out_a_failing_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(status_methods, "READ_WAIT", 0.2)
    now = datetime.now().astimezone()
    async with running(tmp_path, FakeHarness(), FakePlace()) as kernel:
        prices = '{"fake-large": {"freshInput": 10, "cacheWrite": 0, "cacheRead": 0, "output": 50}}'
        await kernel.call("kernel.settings.set", {"key": "kernel.prices", "value": prices})
        kernel.usage.replies["one"] = {
            "a": reply("fake-large", 2000, now),
            "b": reply("house-model", 10, now),
            "c": reply("fake-large", 2000, now - timedelta(days=3)),
        }
        kernel.usage.replies["two"] = {"d": reply("fake-large", 2000, now - timedelta(days=40))}
        for id, how in (("queue.ok", "gives"), ("queue.broken", "fails"), ("queue.slow", "hangs")):
            kernel.contributions.add(INDICATORS, "queue", Waiting(id, how))
        shown = await listed(kernel)

        await kernel.call("kernel.settings.set", {"key": "kernel.spendingPeriod", "value": "week"})
        week = (await listed(kernel))[2]
        await kernel.call("kernel.settings.set", {"key": "kernel.spendingPeriod", "value": "all"})
        ever = (await listed(kernel))[2]
        for name in ("sidebarDisk", "sidebarMemory", "sidebarSpending"):
            await kernel.call("kernel.settings.set", {"key": f"kernel.{name}", "value": False})
        hidden = await listed(kernel)

    assert [item["id"] for item in shown] == [
        "kernel.disk",
        "kernel.memory",
        "kernel.spending",
        "queue.ok",
    ]
    assert shown[0]["share"] is not None
    assert shown[1]["share"] is not None
    assert (shown[2]["value"], shown[2]["label"]) == ("$0.11", "Spent · Today")
    assert (
        "for 4,010 tokens in 1 session. Left out for want of a price: house-model."
        in (shown[2]["detail"])
    )
    assert (week["value"], ever["value"]) == ("$0.22", "$0.33")
    assert "in 2 sessions" in ever["detail"]
    assert [item["id"] for item in hidden] == ["queue.ok"]


@pytest.mark.anyio
async def test_a_failed_plugin_an_unreachable_place_and_a_failed_backup_are_problems(
    tmp_path: Path,
) -> None:
    write_plugin(
        tmp_path / "plugins",
        "broken",
        {"plugin.toml": manifest("broken", module='"plugin.py"'), "plugin.py": "import nowhere\n"},
    )
    async with running(tmp_path, FakeHarness(), FakePlace()) as kernel:
        calm = (await kernel.call("kernel.problems.list"))["problems"]
        unreachable = PlaceState(reachable=False, reason="the network is down")
        kernel.place_changed("fake", unreachable)
        kernel.place_changed("gone-place", unreachable)
        problems = (await kernel.call("kernel.problems.list"))["problems"]

    assert [(problem["source"], problem["id"]) for problem in calm] == [("plugin", "broken")]
    assert calm[0]["title"] == "The plugin Broken failed to load"
    assert "nowhere" in calm[0]["reason"]
    assert calm[0]["page"] == "plugins"
    assert [(problem["id"], problem["page"]) for problem in problems] == [
        ("broken", "plugins"),
        ("fake", "test"),
    ]
    place = problems[-1]
    assert (place["title"], place["reason"]) == (
        "Fake place cannot be reached",
        "the network is down",
    )


def test_the_page_version_changes_with_any_file_of_the_page(tmp_path: Path) -> None:
    (tmp_path / "index.html").write_text("<p>one</p>")
    (tmp_path / "modules").mkdir()
    (tmp_path / "modules" / "app.js").write_text("one")
    first = page_version(tmp_path)
    (tmp_path / "__pycache__").mkdir()
    (tmp_path / "__pycache__" / "x.pyc").write_bytes(b"x")
    same = page_version(tmp_path)
    (tmp_path / "modules" / "app.js").write_text("two")
    os.utime(tmp_path / "modules" / "app.js", ns=(1, 1))
    changed = page_version(tmp_path)

    assert first == same
    assert changed != first
    assert len(first) == 16


@pytest.mark.anyio
async def test_the_kernel_gives_the_version_of_its_page(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "page").mkdir()
    (tmp_path / "page" / "index.html").write_text("<p>one</p>")
    monkeypatch.setattr(status_methods, "PAGE", tmp_path / "page")
    async with running(None, FakeHarness(), FakePlace()) as kernel:
        before = await kernel.call("kernel.page.version")
        (tmp_path / "page" / "index.html").write_text("<p>two, longer</p>")
        after = await kernel.call("kernel.page.version")

    assert before["version"] != after["version"]


def test_a_failed_backup_and_only_places_meant_to_run_are_problems() -> None:
    down = PlaceState(reachable=False, reason="no route")
    states = {"lab": down, "resting": down, "up": PlaceState(reachable=True), "unknown": down}
    places = {"lab": ("Lab", "ssh-place"), "resting": ("Spare", "cloud"), "up": ("Up", "x")}

    found = place_problems(states, places, resting={"resting"})
    backup = backup_problems("the destination refused the copy")

    assert [(problem.id, problem.title, problem.page) for problem in found] == [
        ("lab", "Lab cannot be reached", "ssh-place")
    ]
    assert [(problem.source, problem.title, problem.page) for problem in backup] == [
        ("kernel", "The last backup failed", "backups")
    ]
    assert backup[0].reason == "the destination refused the copy"
    assert backup_problems(None) == []
