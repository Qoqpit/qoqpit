"""Script reached as Podman in the session container tests."""

import csv
import json
import os
import sys
from pathlib import Path
from typing import Any


def has_labels(args: list[str], labels: dict[str, str]) -> bool:
    return all(f"--label={key}={value}" in args for key, value in labels.items())


def main(folder: Path, args: list[str]) -> int:
    assert args.pop(0) == "--remote=false"
    with (folder / "commands").open("a") as log:
        log.write(json.dumps(args) + "\n")
    if args == ["info", "--format", "{{.Host.Security.Rootless}}"]:
        sys.stdout.write("true\n")
        return 0
    if args[:3] == ["image", "exists", "--"]:
        return 0
    command = args[1:] if args[0] == "--default-mounts-file=/dev/null" else args
    operation = ".".join(command[:2])
    if command[:3] == ["container", "inspect", "--format"]:
        operation = "container.mounts"
    if os.environ.get("STAND_IN_FAIL_CALL") == operation:
        return 125
    if os.environ.get("STAND_IN_INVALID_REPLY") == operation:
        sys.stdout.write("{")
        return 0
    file = folder / "resources"
    resources = json.loads(file.read_text())
    if len(args) > 2 and args[1] == "ls":
        sys.stdout.write(json.dumps(inventory(args[0], resources)) + "\n")
        return 0
    code = operate(args, resources)
    file.write_text(json.dumps(resources))
    return code


def inventory(kind: str, resources: dict[str, Any]) -> list[dict[str, Any]]:
    listing = []
    if kind in resources:
        labels = (
            resources[kind]["Config"]["Labels"]
            if kind == "container"
            else resources[kind]["labels"]
        )
        listing.append({"Labels" if kind == "container" else "labels": labels})
    listing.append(
        {"Labels" if kind == "container" else "labels": {"io.qoqpit.session": "unmarked"}}
    )
    return listing


def create(options: list[str], labels: dict[str, str]) -> dict[str, Any]:
    assert has_labels(options, labels)
    mounts = []
    for row in csv.reader(
        arg.removeprefix("--mount=") for arg in options if arg.startswith("--mount=")
    ):
        fields = {
            name: value for name, sep, value in (field.partition("=") for field in row) if sep
        }
        mounts.append(
            {
                "Type": "bind",
                "Source": fields["source"],
                "Destination": fields["target"],
                "RW": "rw" in row,
            }
        )
    if os.environ.get("STAND_IN_EXTRA_MOUNT"):
        mounts.append(
            {"Type": "bind", "Source": "/unexpected", "Destination": "/extra", "RW": True}
        )
    return {"Id": "a" * 64, "Config": {"Labels": labels}, "Mounts": mounts}


def operate(args: list[str], resources: dict[str, Any]) -> int:
    labels = {"io.qoqpit.owner": "owner", "io.qoqpit.session": "example"}
    match args:
        case ["network", "create", *options]:
            assert has_labels(options, labels)
            resources["network"] = {"id": "b" * 64, "labels": labels}
        case ["--default-mounts-file=/dev/null", "container", "create", *options]:
            resources["container"] = create(options, labels)
            sys.stdout.write("a" * 64 + "\n")
        case ["--default-mounts-file=/dev/null", "container", "start", "--", resource_id]:
            assert resource_id == resources["container"]["Id"]
            if os.environ.get("STAND_IN_FAIL_START"):
                return 125
            sys.stdout.write("a" * 64 + "\n")
        case ["container", "inspect", "--format", "{{json .Mounts}}", "--", resource_id]:
            assert resource_id == resources["container"]["Id"]
            sys.stdout.write(json.dumps(resources["container"]["Mounts"]) + "\n")
        case [kind, "exists", "--", "qoqpit-owner-example"]:
            return int(kind not in resources)
        case [kind, "inspect", "--", "qoqpit-owner-example"]:
            sys.stdout.write(json.dumps([resources[kind]]) + "\n")
        case ["container", "rm", "--force", "--ignore", "--", resource_id]:
            assert resource_id == resources.pop("container")["Id"]
        case ["network", "rm", "--ignore", "--", resource_id]:
            assert resource_id == resources.pop("network")["id"]
        case _:
            raise AssertionError(args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(Path(sys.argv[1]), sys.argv[2:]))
