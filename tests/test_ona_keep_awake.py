"""The Ona place plugin keeps a machine awake while it is used, with an Ona CLI stand-in whose
keep-alive is a sleep: a working session keeps its machine and the kernel's, a session
waiting for the person or with a message waiting keeps its own, and each is let go a set
time after its last use; the settings turn keeping off; a keep-alive that fails is a warning
by Settings naming the machine and why, and is tried again."""

import os
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import anyio
import pytest

from qoqpit.kernel.core import Kernel
from qoqpit.kernel.harnesses import HARNESSES
from qoqpit.testing.fake_harness import FakeHarness, Finishes, Takes
from tests.ona_place import CREATED, NEW, OWN, PROVIDER, OnaStandIn, configured, remote_computer
from tests.sessions import IN_A_TERMINAL, create
from tests.ssh_place import Computer, script

pytestmark = pytest.mark.anyio
remote = pytest.fixture(remote_computer)
Session = dict[str, Any]
SIGN_IN = "Error: unauthenticated: the session token expired"
KEEP_AWAKE = ("keepAwake", "letGoAfter", "keepKernelAwake")


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def reading(
    sessions: list[Session], messages: dict[str, list[Session]] | None = None
) -> Callable[..., Awaitable[Any]]:
    """The kernel's answers about its sessions and their messages, as a test sets them."""

    async def read(method: str, params: dict[str, Any] | None = None) -> Any:
        if method == "kernel.sessions.list":
            return {"sessions": sessions}
        assert method == "kernel.messages.list"
        assert params is not None
        return {"messages": (messages or {}).get(params["session"], [])}

    return read


async def kept_machine(ona: OnaStandIn) -> tuple[Any, Clock]:
    """A running machine Qoqpit made, and its provider's keeper on a test's clock."""
    await ona.kernel.call(
        "kernel.places.create", {"provider": PROVIDER, "name": "Disposable", "options": {}}
    )
    ona.change(visible=True, phase="RUNNING")
    await ona.refresh()
    keeper = ona.provider.keeper  # type: ignore[attr-defined]  # the plugin's own part
    with anyio.fail_after(5):
        await keeper.started.wait()
    clock = keeper.clock = Clock()
    return keeper, clock


async def held(keeper: Any, ids: set[str]) -> dict[str, int]:
    """The process of each machine's keep-alive, once each runs."""
    with anyio.fail_after(10):
        while set(keeper.holds) != ids or any(  # noqa: ASYNC110 - they start in the background
            hold.process is None for hold in keeper.holds.values()
        ):
            await anyio.sleep(0.05)
    found = {id: hold.process.pid for id, hold in keeper.holds.items()}
    assert all(hold.process.returncode is None for hold in keeper.holds.values())
    return found


async def gone(pids: dict[str, int]) -> None:
    with anyio.fail_after(10):
        for pid in pids.values():
            while True:
                try:
                    os.kill(pid, 0)
                except ProcessLookupError:
                    break
                await anyio.sleep(0.05)


def keep_alives(ona: OnaStandIn) -> list[list[str]]:
    return sorted(args[3:] for args in ona.calls() if args[:2] == ["environment", "keep-alive"])


async def called(ona: OnaStandIn, expected: list[list[str]]) -> None:
    """Wait until the stand-in was asked for the keep-alives `expected`, and no others."""
    with anyio.move_on_after(10):
        while keep_alives(ona) != sorted(expected):  # noqa: ASYNC110 - the stand-in writes them
            await anyio.sleep(0.05)
    assert keep_alives(ona) == sorted(expected)


def keep_alive(id: str, seconds: int = 900) -> list[str]:
    return [id, "-q", "--", "sleep", str(seconds)]


async def failed(keeper: Any, ids: set[str]) -> None:
    with anyio.fail_after(10):
        while set(keeper.failures) != ids or keeper.holds:  # noqa: ASYNC110 - in the background
            await anyio.sleep(0.05)


async def test_a_working_session_keeps_its_machine_and_the_kernels_awake_until_the_wait_ends(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with configured(tmp_path / "ona", None, monkeypatch) as ona:
        keeper, clock = await kept_machine(ona)
        sessions = [{"id": "s1", "place": CREATED, "state": "working"}]
        keeper.read = reading(sessions)
        await keeper.tick()
        pids = await held(keeper, {NEW, OWN})
        await called(ona, [keep_alive(NEW), keep_alive(OWN)])

        sessions[0]["state"] = "idle"
        clock.now += 14 * 60
        await keeper.tick()
        assert set(keeper.holds) == {NEW, OWN}
        clock.now += 61
        await keeper.tick()
        assert keeper.holds == {}
        await gone(pids)
        assert keeper.failures == {}

        sessions.append({"id": "s2", "place": "local", "state": "starting"})
        await keeper.tick()
        await held(keeper, {OWN})


async def test_a_session_waiting_for_the_person_or_for_a_message_keeps_its_machine_awake(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with configured(tmp_path / "ona", None, monkeypatch) as ona:
        keeper, clock = await kept_machine(ona)
        await ona.kernel.call(
            "kernel.settings.set", {"key": f"{PROVIDER}.keepKernelAwake", "value": False}
        )
        session = {"id": "s1", "place": CREATED, "state": "waiting"}
        message = {"recipient": "s1", "state": "queued"}
        sent = {"recipient": "s9", "state": "queued"}
        keeper.read = reading([session], {"s1": [sent, message]})
        await keeper.tick()
        await held(keeper, {NEW})

        session["state"] = "idle"
        clock.now += 16 * 60
        await keeper.tick()
        await held(keeper, {NEW})
        message["state"] = "offered"
        clock.now += 16 * 60
        await keeper.tick()
        await held(keeper, {NEW})

        session["state"] = "sleeping"
        clock.now += 16 * 60
        await keeper.tick()
        assert keeper.holds == {}
        session["state"], message["state"] = "idle", "delivered"
        await keeper.tick()
        assert keeper.holds == {}


async def test_the_settings_turn_keeping_off_and_set_the_wait(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with configured(tmp_path / "ona", None, monkeypatch) as ona:
        keeper, _clock = await kept_machine(ona)
        kernel = ona.kernel
        settings = {
            each["key"].removeprefix(f"{PROVIDER}."): each
            for each in (await kernel.call("kernel.settings.list"))["settings"]
            if each["owner"] == PROVIDER
        }
        assert [(name, settings[name]["value"]) for name in KEEP_AWAKE] == [
            ("keepAwake", True),
            ("letGoAfter", 15),
            ("keepKernelAwake", True),
        ]
        assert {settings[name]["section"] for name in KEEP_AWAKE} == {"Keep awake"}
        assert settings["letGoAfter"]["choiceLabels"] == [
            "5 minutes",
            "10 minutes",
            "15 minutes",
            "30 minutes",
            "1 hour",
        ]
        assert settings["keepKernelAwake"]["description"] == (
            "Qoqpit itself runs on an Ona machine. It stays on while any session works, so"
            " this page keeps answering."
        )
        assert min(settings[name]["order"] for name in ("config", "context")) > 0

        async def setting(name: str, *, value: object) -> None:
            await kernel.call("kernel.settings.set", {"key": f"{PROVIDER}.{name}", "value": value})

        await setting("keepAwake", value=False)
        await setting("letGoAfter", value=5)
        keeper.read = reading([{"id": "s1", "place": CREATED, "state": "working"}])
        await keeper.tick()
        pids = await held(keeper, {OWN})
        await called(ona, [keep_alive(OWN, 300)])

        await setting("keepKernelAwake", value=False)
        await keeper.tick()
        assert keeper.holds == {}
        await gone(pids)
        await setting("keepAwake", value=True)
        await keeper.tick()
        await held(keeper, {NEW})


async def test_a_failed_keep_alive_is_a_warning_naming_the_machine_and_is_tried_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with configured(tmp_path / "ona", None, monkeypatch) as ona:
        keeper, clock = await kept_machine(ona)
        keeper.read = reading([{"id": "s1", "place": CREATED, "state": "working"}])
        ona.change(keepAliveRefusal=SIGN_IN)
        await keeper.tick()
        await failed(keeper, {NEW, OWN})
        problems = (await ona.kernel.call("kernel.problems.list"))["problems"]
        signed_out = (
            "The machine could not be kept awake and may stop. Sign in to the plugin's Ona"
            " account again to keep it on."
        )
        assert {
            "source": "place",
            "id": CREATED,
            "title": "Disposable: the Ona sign-in expired",
            "reason": signed_out,
            "page": PROVIDER,
        } in problems
        assert {
            "source": "plugin",
            "id": PROVIDER,
            "title": "The kernel's machine: the Ona sign-in expired",
            "reason": signed_out,
            "page": PROVIDER,
        } in problems

        calls = len(keep_alives(ona))
        clock.now += 60
        await keeper.tick()
        assert keeper.holds == {}
        assert len(keep_alives(ona)) == calls

        ona.change(keepAliveRefusal="Error: permission_denied: not allowed")
        clock.now += 300
        await keeper.tick()
        await failed(keeper, {NEW, OWN})
        assert [problem.title for problem in await keeper.problems()] == [
            "Disposable: Ona refused to keep it awake",
            "The kernel's machine: Ona refused to keep it awake",
        ]

        ona.change(keepAliveRefusal=None)
        clock.now += 300
        await keeper.tick()
        await held(keeper, {NEW, OWN})
        assert len(await keeper.problems()) == 2
        clock.now += 60
        await keeper.tick()
        assert await keeper.problems() == []


async def test_a_session_at_work_on_the_machine_keeps_it_awake_through_the_kernel(
    tmp_path: Path, remote: Computer, monkeypatch: pytest.MonkeyPatch
) -> None:
    script(remote.bin / "fake-agent", "exec /bin/sleep 120")
    async with configured(tmp_path / "ona", remote, monkeypatch) as ona:
        kernel = ona.kernel
        keeper, clock = await kept_machine(ona)
        harness = FakeHarness(capabilities=IN_A_TERMINAL)
        kernel.contributions.add(HARNESSES, "test", harness)
        session = await create(kernel, place=CREATED, folder=str(remote.home))
        harness.session(session["id"]).play(Takes("Build the release"))
        await anyio.wait_all_tasks_blocked()
        assert (await kernel.call("kernel.sessions.get", {"id": session["id"]}))[
            "state"
        ] == "working"
        await keeper.tick()
        pids = await held(keeper, {NEW, OWN})

        harness.session(session["id"]).play(Finishes())
        await anyio.wait_all_tasks_blocked()
        clock.now += 15 * 60
        await keeper.tick()
        assert keeper.holds == {}
        await gone(pids)


async def test_the_kernels_switch_says_whether_qoqpit_runs_on_an_ona_machine(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ("ONA_ENVIRONMENT_ID", "GITPOD_ENVIRONMENT_ID", "ONA_API_URL", "GITPOD_API_URL"):
        monkeypatch.delenv(name, raising=False)
    kernel = Kernel(tmp_path / "data")
    await kernel.start()

    async def described() -> str:
        key = {"key": f"{PROVIDER}.keepKernelAwake"}
        text: str = (await kernel.call("kernel.settings.get", key))["description"]
        return text

    assert (await described()).startswith("Qoqpit does not run on an Ona machine now")
    monkeypatch.setenv("ONA_API_URL", "https://test.invalid")
    await kernel.plugins.disable(PROVIDER)
    await kernel.plugins.enable(PROVIDER)
    assert (await described()).startswith("Qoqpit itself runs on an Ona machine. Once the")
