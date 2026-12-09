"""A Podman stand-in with one real local worker and isolated home per fake container."""

import fcntl
import json
import os
import sys
from pathlib import Path
from typing import Any

from tests.podman_session_cli import create


def exec_worker(folder: Path, args: list[str], container: dict[str, Any]) -> None:
    mounts = {mount["Destination"]: mount["Source"] for mount in container["Mounts"]}
    home = folder / container["Id"]
    home.mkdir(exist_ok=True)
    env = os.environ | {
        "HOME": str(home),
        "XDG_DATA_HOME": str(home / ".local/share"),
        "GIT_DIR": mounts["/run/qoqpit-git/git"],
        "GIT_WORK_TREE": args[-1],
        "GIT_CONFIG_COUNT": "1",
        "GIT_CONFIG_KEY_0": "core.hooksPath",
        "GIT_CONFIG_VALUE_0": str(Path(mounts["/run/qoqpit-git/receipts"]) / "hooks"),
    }
    os.execvpe(args[0], args, env)  # noqa: S606 - Run the test worker with the supplied arguments.


def labels(args: list[str]) -> dict[str, str]:
    return dict(
        arg.removeprefix("--label=").split("=", 1) for arg in args if arg.startswith("--label=")
    )


def operate(args: list[str], resources: dict[str, Any]) -> int:
    if args[0] == "--default-mounts-file=/dev/null":
        args.pop(0)
    kind, action, *options = args
    items = resources.setdefault(kind, {})
    if action == "create":
        if kind == "network":
            name = options[-1]
            items[name] = {"id": "b" * 64, "labels": labels(options)}
        else:
            name = next(arg.removeprefix("--name=") for arg in options if arg.startswith("--name="))
            items[name] = create(options, labels(options))
            items[name]["Id"] = name[-32:] * 2
            sys.stdout.write(items[name]["Id"] + "\n")
        return 0
    if action == "ls":
        sys.stdout.write(json.dumps(list(items.values())))
        return 0
    target = options[-1]
    matches = [
        name for name, item in items.items() if target in (name, item.get("Id"), item.get("id"))
    ]
    match action:
        case "exists":
            return int(not matches)
        case "inspect":
            item = items[matches[0]]
            output = item["Mounts"] if "--format" in options else [item]
            sys.stdout.write(json.dumps(output))
        case "start":
            assert matches
        case "rm":
            if matches:
                del items[matches[0]]
        case _:
            raise AssertionError(args)
    return 0


def main(folder: Path, args: list[str]) -> int:
    assert args.pop(0) == "--remote=false"
    if args == ["info", "--format", "{{.Host.Security.Rootless}}"]:
        sys.stdout.write(os.getenv("QOQPIT_PROBE_ROOTLESS", "true") + "\n")
        return 0
    if args[:3] == ["image", "exists", "--"]:
        return int(os.getenv("QOQPIT_PROBE_NO_IMAGE") == "1")
    if args[:1] == ["images"]:
        if os.getenv("QOQPIT_PROBE_IMAGES_FAIL") == "1":
            return 125
        images = os.getenv("QOQPIT_PROBE_IMAGES", "localhost/qoqpit-session:latest").split()
        sys.stdout.write("".join(f"{image}\n" for image in images))
        return 0
    state = folder / "resources.json"
    with (folder / "resources.lock").open("a") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        resources = json.loads(state.read_text())
        if args[:3] == ["exec", "-i", "--"]:
            container = next(
                item for item in resources["container"].values() if item["Id"] == args[3]
            )
        else:
            result = operate(args, resources)
            state.write_text(json.dumps(resources))
            return result
    exec_worker(folder, args[4:], container)
    raise AssertionError("exec returned")


if __name__ == "__main__":
    raise SystemExit(main(Path(sys.argv[1]), sys.argv[2:]))
