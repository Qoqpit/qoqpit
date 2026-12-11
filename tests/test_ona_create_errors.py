import json
import stat
from pathlib import Path

import anyio
import pytest

from qoqpit.kernel.api.table import REFUSED
from tests.ona_place import CREATED, PROVIDER, configured, remote_computer
from tests.sessions import refusal
from tests.ssh_place import Computer

pytestmark = pytest.mark.anyio
remote = pytest.fixture(remote_computer)

DETAILS = (
    "\nAuthorization: Bearer fixture-secret-value"
    "\nhttps://fixture-user:fixture-password@example.invalid/hidden"
    "\n/home/fixture/.ona/private-profile.yaml"
    "\nUnrelated fixture project has a limit of (999/998)"
)
PRIVATE_MARKERS = ("fixture-secret-value", "fixture-password", "private-profile.yaml", "Unrelated")


@pytest.mark.parametrize(
    "case",
    [
        (
            "Error: failed_precondition: creating blank environments is disabled by policy",
            "policy",
            "Ona policy blocks creating a blank environment.",
        ),
        (
            "Error: not_found: repository not found",
            "source",
            "Ona could not use the project or repository. Check the source and its access.",
        ),
        (
            "Error: invalid_argument: environment class not found",
            "class",
            "Ona could not select an environment class. Check the class and region.",
        ),
        (
            "Error: permission_denied: secret more specific than the approved message",
            "permissions",
            "Ona refused access to create the environment. Check the dedicated account's access.",
        ),
        (
            "Error: failed_precondition: maximum running environments reached (3/3)",
            "limit",
            "Ona has 3 of 3 running environments. Stop an unused environment, then try again.",
        ),
    ],
    ids=["policy", "source", "class", "permissions", "limit"],
)
async def test_recognized_cli_create_refusals_return_only_safe_facts(
    tmp_path: Path,
    remote: Computer,
    monkeypatch: pytest.MonkeyPatch,
    case: tuple[str, str, str],
) -> None:
    provided, category, safe_reason = case
    async with configured(tmp_path / "ona", remote, monkeypatch) as ona:
        ona.change(quota=provided + DETAILS)
        err = await refusal(
            ona.kernel, "kernel.places.create", {"provider": PROVIDER, "name": "New"}
        )
        assert err.code == REFUSED
        assert err.data["reason"] == safe_reason
        assert err.data["category"] == category
        assert err.data["cliExitStatus"] == 1
        assert err.data["providerCode"] == provided.split(": ")[1]
        assert "diagnosticFile" not in err.data
        assert not any(marker in json.dumps(err.data) for marker in PRIVATE_MARKERS)
        assert "999" not in json.dumps(err.data)
        assert [args[0] for args in ona.lifecycle_calls()] == ["create"]


@pytest.mark.parametrize(
    "case",
    [
        (
            (
                "Error: failed_precondition: failed to resolve the runner configuration: "
                "fixture-secret-value"
            ),
            "failed_precondition",
            "failed to resolve the runner configuration",
        ),
        (
            "Error: failed_precondition: provider message containing fixture-secret-value",
            "failed_precondition",
            None,
        ),
        ("unknown shape including fixture-secret-value", None, None),
    ],
    ids=["safe-context", "status-only", "unrecognized-format"],
)
async def test_unknown_create_refusal_only_keeps_an_owner_only_report_with_allowed_fields(
    tmp_path: Path,
    remote: Computer,
    monkeypatch: pytest.MonkeyPatch,
    case: tuple[str, str | None, str | None],
) -> None:
    provided, code, trace = case
    async with configured(tmp_path / "ona", remote, monkeypatch) as ona:
        ona.change(
            quota=provided
            + DETAILS
            + "\ndebug: failed to load the project initializer: fixture-secret-value"
        )
        err = await refusal(
            ona.kernel, "kernel.places.create", {"provider": PROVIDER, "name": "New"}
        )
        assert err.code == REFUSED
        assert err.data["category"] == "unknown"
        assert err.data["providerCode"] == code
        assert "count" not in err.data
        assert "trace" not in err.data
        relative = Path(err.data["diagnosticFile"])
        assert relative.parts[:2] == ("plugin-data", "ona-place")
        assert relative.name.startswith("create-refusal-")
        assert ona.kernel.data is not None
        report = ona.kernel.data / relative
        assert stat.S_IMODE(report.stat().st_mode) == 0o600
        contents = report.read_text(encoding="utf-8")
        assert json.loads(contents) == {
            "operation": "environment.create",
            "cliExitStatus": 1,
            "providerCode": code,
            "category": "unknown",
            **({"trace": trace} if trace else {}),
        }
        assert not any(marker in contents + json.dumps(err.data) for marker in PRIVATE_MARKERS)
        assert [args[0] for args in ona.lifecycle_calls()] == ["create"]


@pytest.mark.parametrize(
    "source",
    [
        "00000000-0000-4000-8000-000000000044",
        "https://github.com/mariusz-sieraczkiewicz/qoqpit.git",
    ],
    ids=["project", "qoqpit-https"],
)
async def test_explicit_source_and_enabled_regional_class_reach_the_cli(
    tmp_path: Path, remote: Computer, monkeypatch: pytest.MonkeyPatch, source: str
) -> None:
    async with configured(tmp_path / "ona", remote, monkeypatch) as ona:
        ona.change(
            classes=[
                {"id": "large-us", "name": "Large", "runner": "US-EAST", "enabled": True},
                {"id": "disabled", "name": "Large", "runner": "EU-CENTRAL", "enabled": False},
                {"id": "large-eu", "name": "Large", "runner": "EU-CENTRAL", "enabled": True},
            ]
        )
        inventory = await anyio.run_process(
            [
                str(ona.data / "ona"),
                "--config",
                str(ona.config),
                "--context",
                "qoqpit-test",
                "environment",
                "list-classes",
                "-o",
                "json",
            ],
            env={},
        )
        (selected,) = [
            item["id"]
            for item in json.loads(inventory.stdout)
            if item["name"] == "Large" and item["runner"] == "EU-CENTRAL" and item["enabled"]
        ]
        created = await ona.kernel.call(
            "kernel.places.create",
            {
                "provider": PROVIDER,
                "name": "Disposable",
                "options": {
                    "source": source,
                    "classId": selected,
                },
            },
        )
        assert created["id"] == CREATED
        assert ona.lifecycle_calls() == [
            ["create", source, "--class-id=large-eu", "--name=Disposable", "--dont-wait"]
        ]
