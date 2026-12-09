"""Arguments and representative replies of the installed Ona CLI, with no Ona access."""

import json
import os
import shlex
import shutil
import sys
from pathlib import Path
from typing import Any

NEW = "00000000-0000-4000-8000-000000000023"


def row(state: dict[str, Any], id: str) -> dict[str, Any]:
    own = id == state["own"]
    return {
        "id": id,
        "metadata": {"name": "Kernel" if own else state["name"]},
        "spec": {"desiredPhase": f"ENVIRONMENT_PHASE_{'RUNNING' if own else state['desired']}"},
        "status": {"phase": f"ENVIRONMENT_PHASE_{'RUNNING' if own else state['phase']}"},
    }


def environment(folder: Path, state: dict[str, Any], args: list[str]) -> None:
    match args:
        case ["list-classes", "-o", "json"]:
            sys.stdout.write(json.dumps(state.get("classes", [])) + "\n")
        case ["list", "-o", "json"]:
            if state.get("listRefused"):
                sys.exit("Error: permission_denied: cannot list environments")
            if state.get("badList"):
                sys.stdout.write("inventory unavailable\n")
                return
            if (remaining := state.get("listsBeforeCapacity")) is not None:
                state["listsBeforeCapacity"] = max(0, remaining - 1)
                if remaining == 0:
                    state.update(
                        visible=True, name="Unrelated fixture", phase="RUNNING", desired="RUNNING"
                    )
                (folder / "inventory.json").write_text(json.dumps(state))
            ids = [state["own"]]
            if state.get("visible"):
                ids.append(NEW)
            ids.extend(state.get("other", []))
            sys.stdout.write(json.dumps([row(state, id) for id in ids]) + "\n")
        case ["get", id, "-o", "json"]:
            if id == NEW and not (state.get("visible") or state.get("direct")):
                sys.exit("Error: not_found: environment not found")
            reply = state.get("directResponse")
            sys.stdout.write((reply if reply is not None else json.dumps([row(state, id)])) + "\n")
        case _:
            operation(folder, state, args)


def operation(folder: Path, state: dict[str, Any], args: list[str]) -> None:
    match args:
        case ["create", *options]:
            if state.get("quota"):
                sys.exit(state["quota"])
            name = next(arg.split("=", 1)[1] for arg in options if arg.startswith("--name="))
            state.update(name=name, phase="CREATING", desired="RUNNING")
            if state.get("automatic"):
                state.update(visible=True, phase="RUNNING")
            (folder / "inventory.json").write_text(json.dumps(state))
            reply = {"msg": "Environment created"}
            if state.get("ambiguousCreate"):
                sys.stdout.write("unparsed stand-in output\n")
            else:
                reply["environmentId"] = NEW
            sys.stderr.write(json.dumps(reply) + "\n")
        case ["ssh", id, "--start=false", *options]:
            connect(folder, state, id, options)
        case [action, _, "--dont-wait"] if action in ("start", "stop", "delete"):
            transition(folder, state, action)
        case ["keep-alive", "--environment-id", _, "-q", "--", "sleep", seconds]:
            if refusal := state.get("keepAliveRefusal"):
                sys.exit(refusal)
            os.execv("/bin/sleep", ["sleep", seconds])  # noqa: S606 - the kept machine's stand-in
        case _:
            sys.exit("unsupported fake Ona operation")


def connect(folder: Path, state: dict[str, Any], id: str, options: list[str]) -> None:
    if state.get("stdio"):
        connect_stdio(folder, state, id, options)
        return
    if id != NEW or state["phase"] != "RUNNING" or state.get("sshUnavailable"):
        sys.exit("SSH is not ready")
    if any("qoqpit-ona-native-" in arg for arg in options):
        manual_preparation(folder, state, options[-1])
        return
    if state.get("requirePreparation") and not state.get("prepared"):
        sys.exit("Host prerequisites are unavailable")
    command = options[options.index("--") + 1 :]
    ssh = shutil.which("ssh")
    if ssh is None:
        sys.exit("test SSH client is unavailable")
    os.execv(ssh, [ssh, *command[:-3], "--", "qoqpit-test", *command[-3:]])  # noqa: S606 fixed loopback test command


def connect_stdio(folder: Path, state: dict[str, Any], id: str, options: list[str]) -> None:
    if id not in {NEW, state["own"]} or (id != state["own"] and state["phase"] != "RUNNING"):
        sys.exit("SSH is not ready")
    shell, option, argument = options[-3:]
    assert (shell, option) == ("sh", "-c")
    [remote_command] = shlex.split(argument)
    home = folder / "machine"
    environment = {"HOME": str(home), "PATH": str(home / "bin"), "LANG": "C.UTF-8"}
    os.chdir(home)
    os.execve("/bin/sh", ["sh", "-c", remote_command], environment)  # noqa: S606 - private fixture shell


def manual_preparation(folder: Path, state: dict[str, Any], command: str) -> None:
    if not state.get("requirePreparation"):
        sys.exit("manual preparation is disabled in this fixture")
    if command == "'echo QOQPIT_NATIVE_SSH_READY'":
        sys.stdout.write("QOQPIT_NATIVE_SSH_READY\n")
    elif "QOQPIT_PREREQUISITES_READY" in command:
        if status := state.get("preparationExit"):
            sys.exit(status)
        state["prepared"] = True
        (folder / "inventory.json").write_text(json.dumps(state))
        sys.stdout.write("QOQPIT_PREREQUISITES_READY\n")
    else:
        sys.exit("unknown manual preparation command")


def transition(folder: Path, state: dict[str, Any], action: str) -> None:
    if state.get("quota"):
        sys.exit(state["quota"])
    state["desired"] = {"start": "RUNNING", "stop": "STOPPED", "delete": "DELETED"}[action]
    if state.get("automatic"):
        phase = {"start": "RUNNING", "stop": "STOPPED", "delete": "DELETED"}[action]
        state.update(phase=phase, visible=action != "delete")
    elif action == "start":
        state["phase"] = "STARTING"
    (folder / "inventory.json").write_text(json.dumps(state))


def main(argv: list[str]) -> None:
    config, location, context, name, *args = argv
    assert (config, context, name) == ("--config", "--context", "qoqpit-test")
    assert "ONA_TOKEN" not in os.environ
    source = Path(location)
    identity = json.loads(source.read_text())
    folder = source.parent
    state = json.loads((folder / "inventory.json").read_text())
    with (folder / "calls.jsonl").open("a") as calls:
        calls.write(json.dumps(args) + "\n")
    if args[:2] == ["--timeout", "30s"]:
        args = args[2:]
    if args == ["whoami", "-o", "json"]:
        sys.stdout.write(
            json.dumps([{"name": "Qoqpit test", "org": "Test", "organizationId": "org"} | identity])
            + "\n"
        )
    elif args[0] == "environment":
        environment(folder, state, args[1:])
    else:
        sys.exit("unsupported fake Ona command")


if __name__ == "__main__":
    main(sys.argv[1:])
