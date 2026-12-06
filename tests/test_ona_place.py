import json
import stat
from pathlib import Path

import anyio
import pytest

from qoqpit.kernel.api.events import Connection
from qoqpit.kernel.api.table import INVALID_PARAMS, REFUSED
from qoqpit.kernel.harnesses import HARNESSES, Usage
from qoqpit.kernel.place_methods import PHASE_CHANGED
from qoqpit.kernel.places import PlaceUnreachableError
from qoqpit.testing.fake_harness import Ends, FakeHarness, Says
from tests.ona_place import (
    CREATED,
    NEW,
    OWN,
    PROVIDER,
    OnaStandIn,
    configured,
    remote_computer,
    run_manual_check,
)
from tests.sessions import IN_A_TERMINAL, create, received, refusal
from tests.ssh_place import Computer, script

pytestmark = pytest.mark.anyio
remote = pytest.fixture(remote_computer)


async def make(ona: OnaStandIn, **options: str) -> str:
    result = await ona.kernel.call(
        "kernel.places.create", {"provider": PROVIDER, "name": "Disposable", "options": options}
    )
    assert result["id"] == CREATED
    assert result["machine"]["phase"] == "starting"
    return CREATED


def ssh_attempts(ona: OnaStandIn) -> list[list[str]]:
    return [args[:4] for args in ona.calls() if args[:2] == ["environment", "ssh"]]


async def test_listing_leaves_an_unused_running_place_ready_to_start_a_session(
    tmp_path: Path, remote: Computer, monkeypatch: pytest.MonkeyPatch
) -> None:
    script(remote.bin / "fake-agent", "exec /bin/sleep 120")
    async with configured(tmp_path / "ona", remote, monkeypatch) as ona:
        kernel = ona.kernel
        id = await make(ona)
        ona.change(visible=True, phase="RUNNING")
        await ona.refresh()

        listed = await kernel.call("kernel.terminals.list")
        place = next(place for place in listed["places"] if place["id"] == id)
        assert place["machine"]["phase"] == "running"
        assert place["reachable"]
        assert not any(terminal["place"] == id for terminal in listed["terminals"])
        assert ssh_attempts(ona) == []

        kernel.contributions.add(HARNESSES, "test", FakeHarness(capabilities=IN_A_TERMINAL))
        session = await create(kernel, place=id, folder=str(remote.home))
        listed = await kernel.call("kernel.terminals.list")
        assert any(
            terminal["place"] == id
            and terminal["name"] == session["terminal"]
            and terminal["alive"]
            for terminal in listed["terminals"]
        )
        assert ssh_attempts(ona) == [["environment", "ssh", NEW, "--start=false"]]


async def test_listing_keeps_a_standalone_terminal_without_an_agent_session(
    tmp_path: Path, remote: Computer, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with configured(tmp_path / "ona", remote, monkeypatch) as ona:
        kernel = ona.kernel
        id = await make(ona)
        ona.change(visible=True, phase="RUNNING")
        await ona.refresh()

        terminal = await kernel.call(
            "kernel.terminals.start",
            {"place": id, "name": "standalone", "command": ["sleep", "120"]},
        )
        assert (await kernel.call("kernel.sessions.list"))["sessions"] == []
        assert terminal in (await kernel.call("kernel.terminals.list"))["terminals"]


async def test_created_id_is_listed_before_ona_lists_it_and_running_can_precede_ssh(
    tmp_path: Path, remote: Computer, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with configured(tmp_path / "ona", remote, monkeypatch) as ona:
        kernel = ona.kernel
        events = Connection()
        kernel.events.subscribe(events, [PHASE_CHANGED], None)
        id = await make(ona, source="https://test.invalid/work/tree/example", classId="small")
        await ona.refresh()
        places = (await kernel.call("kernel.terminals.list"))["places"]
        added = next(p for p in places if p["id"] == id)
        assert added["machine"]["phase"] == "starting"
        assert not added["reachable"]

        ona.change(visible=True, phase="RUNNING", sshUnavailable=True)
        await ona.refresh()
        assert (await kernel.call("kernel.places.phase", {"id": id}))["machine"][
            "phase"
        ] == "running"
        assert not (await ona.place().state()).reachable
        ona.change(sshUnavailable=False)
        with anyio.fail_after(10):
            while not (await ona.place().state()).reachable:  # noqa: ASYNC110 verifies SSH backoff
                await anyio.sleep(0.1)
        assert (await ona.place().run(["echo", "ready"], 1)).stdout == b"ready\n"
        assert remote.connections() == 1
        await ona.refresh()
        assert [e["payload"]["machine"]["phase"] for e in received(events)] == [
            "starting",
            "running",
        ]
        called = next(args for args in ona.calls() if args[2:4] == ["environment", "create"])
        assert called[4:] == [
            "https://test.invalid/work/tree/example",
            "--class-id=small",
            "--name=Disposable",
            "--dont-wait",
        ]


async def test_stop_and_restart_preserve_the_session_and_reads_never_wake_it(
    tmp_path: Path, remote: Computer, monkeypatch: pytest.MonkeyPatch
) -> None:
    script(remote.bin / "fake-agent", "exec /bin/sleep 120")
    async with configured(tmp_path / "ona", remote, monkeypatch) as ona:
        kernel = ona.kernel
        id = await make(ona)
        ona.change(visible=True, phase="RUNNING")
        await ona.refresh()
        harness = FakeHarness(capabilities=IN_A_TERMINAL)
        kernel.contributions.add(HARNESSES, "test", harness)
        session = await create(kernel, place=id, folder=str(remote.home))
        ref = {"id": session["id"]}
        harness.session(session["id"]).play(Says("Saved before stop.", Usage("r1", "fake-small")))
        await anyio.wait_all_tasks_blocked()
        before = await kernel.call("kernel.sessions.chat", ref)
        assert any(e.get("text") == "Saved before stop." for e in before["events"])

        await kernel.call("kernel.places.stop", {"id": id})
        await ona.refresh()
        assert (await kernel.call("kernel.places.phase", {"id": id}))["machine"][
            "phase"
        ] == "stopping"
        ona.reboot()
        harness.session(session["id"]).play(Ends())
        await anyio.wait_all_tasks_blocked()
        ona.change(phase="STOPPED")
        await ona.refresh()

        await kernel.call("kernel.terminals.list")
        stopped = await kernel.call("kernel.sessions.get", ref)
        assert (stopped["state"], stopped["reason"]) == ("interrupted", "the machine is stopped")
        assert await kernel.call("kernel.sessions.chat", ref) == before
        with pytest.raises(PlaceUnreachableError, match="stopped"):
            await ona.place().run(["true"], 1)
        assert (await refusal(kernel, "kernel.sessions.resume", ref)).code == REFUSED
        assert not any("start" in args for args in ona.calls())

        await kernel.call("kernel.places.start", {"id": id})
        ona.change(phase="RUNNING")
        await ona.refresh()
        resumed = await kernel.call("kernel.sessions.resume", ref)
        assert resumed["id"] == session["id"]
        assert resumed["conversation"] == session["conversation"]
        assert resumed["state"] == "idle"
        assert "--resume" in harness.launches[session["id"]].command


async def test_account_capacity_kernel_protection_and_invalid_lifecycle_requests(
    tmp_path: Path, remote: Computer, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with configured(tmp_path / "ona", remote, monkeypatch, total=1) as ona:
        kernel = ona.kernel
        (provider,) = (await kernel.call("kernel.places.providers"))["providers"]
        assert provider["account"] == "Qoqpit test (Test, test-user)"
        assert provider["reason"] is None
        for action in ("stop", "delete"):
            assert (
                await refusal(kernel, f"kernel.places.{action}", {"id": f"ona-{OWN}"})
            ).code == REFUSED
        assert (await refusal(kernel, "kernel.places.start", {"id": "local"})).code == REFUSED
        request = {"provider": PROVIDER, "name": "Disposable"}
        assert (
            await refusal(kernel, "kernel.places.create", request | {"provider": "missing"})
        ).code == INVALID_PARAMS
        assert (
            await refusal(kernel, "kernel.places.create", request | {"options": {"arbitrary": 1}})
        ).code == REFUSED
        limit = await refusal(kernel, "kernel.places.create", request)
        assert limit.code == REFUSED
        assert {k: limit.data[k] for k in ("kind", "count", "limit")} == {
            "kind": "total",
            "count": 1,
            "limit": 1,
        }
        assert "Delete an unused environment" in limit.data["reason"]
        assert not any(set(args) & {"create", "start", "stop", "delete"} for args in ona.calls())


async def test_provider_rejection_returns_figures_and_account_changes_block_mutations(
    tmp_path: Path, remote: Computer, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with configured(tmp_path / "ona", remote, monkeypatch) as ona:
        kernel = ona.kernel
        ona.change(quota="Error: failed_precondition: maximum running environments reached (1/1)")
        params = {"provider": PROVIDER, "name": "Disposable"}
        result = await refusal(kernel, "kernel.places.create", params)
        assert result.data["count"] == result.data["limit"] == 1
        assert result.data["cliExitStatus"] == 1
        assert "Stop an unused environment" in result.data["reason"]
        ona.change(quota=None)
        result = await refusal(kernel, "kernel.places.create", params)
        assert result.data["count"] == result.data["limit"] == 1
        assert "cliExitStatus" not in result.data
        ona.config.write_text('{"id":"other-user","host":"https://test.invalid"}')
        result = await refusal(kernel, "kernel.places.create", params)
        assert "account changed" in result.data["reason"]
        assert sum("create" in args for args in ona.calls()) == 1


async def test_delete_ends_running_sessions_only_with_permission(
    tmp_path: Path, remote: Computer, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with configured(tmp_path / "ona", remote, monkeypatch) as ona:
        kernel = ona.kernel
        id = await make(ona)
        ona.change(visible=True, phase="RUNNING")
        await ona.refresh()
        kernel.contributions.add(HARNESSES, "test", FakeHarness())
        session = await create(kernel, place=id, folder=str(remote.home))
        request = {"id": id}
        assert (await refusal(kernel, "kernel.places.delete", request)).code == REFUSED
        assert not any("delete" in args for args in ona.calls())
        deleted = await kernel.call("kernel.places.delete", request | {"endSessions": True})
        assert deleted["machine"]["phase"] == "deleting"
        assert (await kernel.call("kernel.sessions.get", {"id": session["id"]}))["state"] == "ended"
        assert any(
            args[2:] == ["environment", "delete", NEW, "--dont-wait"] for args in ona.calls()
        )


@pytest.mark.parametrize("mode", ["authorized", "preflight"])
async def test_manual_check_only_mutates_a_disposable_with_a_confirmed_create_id(
    tmp_path: Path, remote: Computer, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    async with configured(tmp_path / "ona", remote, monkeypatch) as ona:
        ona.change(automatic=True)
        run = await run_manual_check(ona, preflight=mode == "preflight")
        operations = ona.lifecycle_calls()
        if mode == "preflight":
            assert run.returncode == 0
            assert b"Verified Ona account and organization" in run.stdout
            assert b"1/1 running" in run.stdout
            assert not operations
        else:
            assert run.returncode == 0, (run.stdout, run.stderr)
            assert b"Create request to first usable SSH:" in run.stdout
            assert b"Start after stop to usable SSH:" in run.stdout
            assert f"Deleted {NEW}".encode() in run.stdout
            assert operations[0][:2] == ["create", "from-scratch"]
            assert operations[1:] == [
                [action, NEW, "--dont-wait"] for action in ("stop", "start", "delete")
            ]


@pytest.mark.parametrize(
    "case",
    [
        (
            {"listsBeforeCapacity": 1},
            b"Create diagnostic: Qoqpit stopped before invoking the Ona CLI create command.",
            b"Ona has 2 of 2 running environments.",
            [],
            "none",
        ),
        (
            {"quota": "Error: permission_denied: raw-error-secret"},
            b"Create diagnostic: Ona CLI failed with exit status 1.",
            b"Ona refused access to create the environment.",
            ["create"],
            "none",
        ),
        (
            {"quota": "Error: failed_precondition: raw-error-secret"},
            b"Create diagnostic: Ona provider code failed_precondition.",
            b"The refusal did not match a known reason.",
            ["create"],
            "none",
        ),
        (
            {"ambiguousCreate": True},
            b"Create diagnostic: Ona CLI returned exit status 0 without a confirmed ID.",
            b"Ona did not return one environment ID.",
            ["create"],
            NEW,
        ),
    ],
    ids=["local-limit", "cli-refusal", "unrecognized-refusal", "missing-id"],
)
async def test_manual_check_reports_create_failure_without_stop_or_delete(
    tmp_path: Path,
    remote: Computer,
    monkeypatch: pytest.MonkeyPatch,
    case: tuple[dict[str, object], bytes, bytes, list[str], str],
) -> None:
    provider_state, diagnostic, reason, commands, match = case
    async with configured(tmp_path / "ona", remote, monkeypatch) as ona:
        ona.change(automatic=True, **provider_state)
        run = await run_manual_check(ona)
        assert run.returncode == 1
        assert diagnostic in run.stdout.splitlines()
        assert b"Create diagnostic: Qoqpit RPC code -32004." in run.stdout.splitlines()
        assert reason in run.stdout
        assert f"New inventory matches: {match}.".encode() in run.stdout
        assert [args[0] for args in ona.lifecycle_calls()] == commands
        assert not run.stderr
        output = run.stdout
        assert b"raw-error-secret" not in output
        assert b"unparsed stand-in output" not in output
        assert b"Environment created" not in output
        assert b"Unrelated fixture" not in output
        assert str(ona.config).encode() not in output


async def test_manual_check_preserves_only_the_private_sanitized_refusal(
    tmp_path: Path, remote: Computer, monkeypatch: pytest.MonkeyPatch
) -> None:
    destination = tmp_path / "private-evidence"
    destination.mkdir(mode=0o700)
    async with configured(tmp_path / "ona", remote, monkeypatch) as ona:
        ona.change(
            quota=(
                "Error: failed_precondition: failed to create the environment: "
                "failed to resolve the runner configuration: "
                "https://fixture:sentinel-value@example.invalid/private\n"
                "debug: /private/sentinel-profile.yaml"
            )
        )
        run = await run_manual_check(ona, diagnostics_dir=destination)
        assert run.returncode == 1
        assert [args[0] for args in ona.lifecycle_calls()] == ["create"]
    (saved,) = destination.iterdir()
    assert stat.S_IMODE(saved.stat().st_mode) == 0o600
    expected = "failed to resolve the runner configuration"
    assert json.loads(saved.read_bytes()) == {
        "operation": "environment.create",
        "category": "unknown",
        "providerCode": "failed_precondition",
        "cliExitStatus": 1,
        "trace": expected,
    }
    output = run.stdout + run.stderr
    assert expected.encode() not in output
    assert saved.name.encode() not in output
    assert str(destination).encode() not in output
    assert b"sentinel" not in output + saved.read_bytes()


async def test_manual_check_rejects_non_private_evidence_before_create(
    tmp_path: Path, remote: Computer, monkeypatch: pytest.MonkeyPatch
) -> None:
    destination = tmp_path / "shared-evidence"
    destination.mkdir()
    destination.chmod(0o755)
    async with configured(tmp_path / "ona", remote, monkeypatch) as ona:
        run = await run_manual_check(ona, diagnostics_dir=destination)
        assert run.returncode == 1
        assert b"Use an existing owner-only diagnostics directory" in run.stdout
        assert str(destination).encode() not in run.stdout + run.stderr
        assert not ona.lifecycle_calls()


async def test_running_limit_refuses_create_and_start_with_a_parked_place(
    tmp_path: Path, remote: Computer, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with configured(tmp_path / "ona", remote, monkeypatch, running=1) as ona:
        kernel = ona.kernel
        ona.change(name="Parked", visible=True, phase="STOPPED", desired="STOPPED")
        await ona.refresh()
        assert (await kernel.call("kernel.places.phase", {"id": CREATED}))["machine"][
            "phase"
        ] == "stopped"
        ignored = await kernel.call("kernel.places.stop", {"id": CREATED})
        assert ignored["machine"]["phase"] == "stopped"
        for method, params in (
            ("kernel.places.create", {"provider": PROVIDER, "name": "Beyond limit"}),
            ("kernel.places.start", {"id": CREATED}),
        ):
            error = await refusal(kernel, method, params)
            assert error.code == REFUSED
            assert error.data == {
                "reason": "Ona has 1 of 1 running environments. "
                "Stop an unused environment, then try again.",
                "kind": "running",
                "count": 1,
                "limit": 1,
            }
        assert not any(set(args) & {"create", "start", "stop", "delete"} for args in ona.calls())


@pytest.mark.parametrize(
    ("reply", "reason"),
    [
        ("[]", "Ona returned invalid environment details"),
        (
            f'[{{"id":"{OWN}","status":{{"phase":"ENVIRONMENT_PHASE_RUNNING"}}}}]',
            "Ona returned a different environment ID",
        ),
    ],
)
async def test_exact_id_lookup_recovers_visibility_and_rejects_an_unrelated_response(
    tmp_path: Path, remote: Computer, monkeypatch: pytest.MonkeyPatch, reply: str, reason: str
) -> None:
    async with configured(tmp_path / "ona", remote, monkeypatch) as ona:
        kernel = ona.kernel
        id = await make(ona)
        phase = {"id": id}
        ona.change(direct=True, phase="STOPPED", desired="RUNNING", directResponse=reply)
        error = await refusal(kernel, "kernel.places.stop", phase)
        assert error.code == REFUSED
        assert error.data["reason"] == reason
        assert (await kernel.call("kernel.places.phase", phase))["machine"]["phase"] == "starting"

        ona.change(directResponse=None)
        await ona.refresh()
        assert (await kernel.call("kernel.places.phase", phase))["machine"]["phase"] == "starting"

        ona.change(desired="STOPPED")
        await ona.refresh()
        assert (await kernel.call("kernel.places.phase", phase))["machine"]["phase"] == "stopped"
        assert not any(set(args) & {"stop", "start", "delete", "ssh"} for args in ona.calls())


async def test_a_bad_inventory_blocks_opening_ssh_until_ona_recovers(
    tmp_path: Path, remote: Computer, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with configured(tmp_path / "ona", remote, monkeypatch) as ona:
        kernel = ona.kernel
        id = await make(ona)
        ona.change(visible=True, phase="RUNNING")
        await ona.refresh()
        ona.change(badList=True)
        error = await refusal(kernel, "kernel.places.stop", {"id": id})
        assert error.data["reason"] == "Ona returned an invalid environment list"
        state = await ona.place().state()
        assert not state.reachable
        assert state.reason == error.data["reason"]
        assert not any(set(args) & {"stop", "ssh"} for args in ona.calls())

        ona.change(badList=False)
        await ona.refresh()
        assert (await ona.place().state()).reachable
        assert remote.connections() == 1


async def test_lifecycle_rejection_preserves_phase_for_an_explicit_retry(
    tmp_path: Path, remote: Computer, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with configured(tmp_path / "ona", remote, monkeypatch) as ona:
        kernel = ona.kernel
        ona.change(name="Parked", visible=True, phase="STOPPED", desired="STOPPED")
        await ona.refresh()
        params = {"id": CREATED}
        ona.change(quota="Error: permission_denied: cannot start the environment")
        error = await refusal(kernel, "kernel.places.start", params)
        assert error.code == REFUSED
        assert "configuration and permissions" in error.data["reason"]
        assert (await kernel.call("kernel.places.phase", params))["machine"]["phase"] == "stopped"

        ona.change(quota=None)
        started = await kernel.call("kernel.places.start", params)
        assert started["machine"]["phase"] == "starting"
        assert sum("start" in args for args in ona.calls()) == 2


async def test_provider_rejects_the_configured_kernel_id_if_the_host_reports_another(
    tmp_path: Path, remote: Computer, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with configured(tmp_path / "ona", remote, monkeypatch) as ona:
        kernel = ona.kernel
        await kernel.settings.write(f"{PROVIDER}.kernelMachineId", value=NEW)
        before = ona.calls()
        await kernel.plugins.disable(PROVIDER)
        plugin = await kernel.plugins.enable(PROVIDER)
        assert plugin.state == "failed"
        assert plugin.reason is not None
        assert "disagrees with the host" in plugin.reason
        assert ona.calls() == before
