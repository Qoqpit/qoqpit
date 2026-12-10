"""Use the local Podman executable, saying in plain words why it cannot run sessions here
from what it answers, without passing its diagnostic output on."""

import subprocess

import anyio

from qoqpit.kernel.places import PlaceUnreachableError
from qoqpit.kernel.processes import run_process

DEFAULT_IMAGE = "localhost/qoqpit-session:latest"
COMMAND_TIME = 10
ROOTLESS = ("info", "--format", "{{.Host.Security.Rootless}}")
INSTALL_PODMAN = (
    "Podman is not installed on this computer. Install it to run sessions in containers."
)
NOT_ANSWERING = (
    "Podman on this computer does not answer. Run `podman --remote=false info` in a terminal "
    "to see why."
)
NO_USER_NAMESPACES = (
    "This computer does not allow rootless containers: it blocks user namespaces, as a "
    "computer inside another container often does. Nothing installed here changes that; run "
    "container sessions on a computer or machine that allows them."
)
AS_ROOT = (
    "Qoqpit runs as root here, and container sessions run only in rootless Podman. Run Qoqpit "
    "as an ordinary user."
)
NOT_STARTING = (
    "Podman on this computer could not start. Run `podman --remote=false info` in a terminal "
    "to see why."
)
BLOCKED = (b"cannot clone", b"cannot re-exec", b"user namespace", b"newuidmap", b"newgidmap")


def podman_command(*args: str) -> tuple[str, ...]:
    return ("podman", "--remote=false", *args)


async def podman_call(*args: str) -> subprocess.CompletedProcess[bytes]:
    try:
        with anyio.fail_after(COMMAND_TIME):
            return await run_process(podman_command(*args), stdin=subprocess.DEVNULL)
    except FileNotFoundError as error:
        raise PlaceUnreachableError(INSTALL_PODMAN) from error
    except TimeoutError as error:
        raise PlaceUnreachableError(NOT_ANSWERING) from error
    except OSError as error:
        raise PlaceUnreachableError(
            "The Podman program on this computer cannot be run. Check it with "
            "`podman --remote=false info` in a terminal."
        ) from error


def rootless_refusal(info: subprocess.CompletedProcess[bytes]) -> str | None:
    """Why Podman's answer to `ROOTLESS` rules sessions out, in plain words, or None when it
    runs rootless."""
    answer = info.stdout.strip()
    if info.returncode == 0 and answer == b"true":
        return None
    if info.returncode == 0 and answer == b"false":
        return AS_ROOT
    said = (info.stderr or b"").lower()
    if any(sign in said for sign in BLOCKED):
        return NO_USER_NAMESPACES
    return NOT_STARTING


async def require_image(image: str) -> None:
    if (refusal := rootless_refusal(await podman_call(*ROOTLESS))) is not None:
        raise PlaceUnreachableError(refusal)
    exists = await podman_call("image", "exists", "--", image)
    if exists.returncode == 1:
        reason = (
            f"The session image {image} is not installed in Podman on this computer. Build it "
            "with `podman build -t localhost/qoqpit-session:latest -f Containerfile .`."
            if image == DEFAULT_IMAGE
            else f"The image {image} is not installed in Podman on this computer. Choose an "
            "installed one from `podman --remote=false images`."
        )
        raise PlaceUnreachableError(reason)
    if exists.returncode != 0:
        raise PlaceUnreachableError(
            "Podman could not read its images on this computer. Run "
            "`podman --remote=false images` in a terminal to see why."
        )


IMAGES = ("images", "--format", "{{.Repository}}:{{.Tag}}")


async def installed_images() -> list[str]:
    """The images installed in this computer's Podman, each once, in Podman's order; those
    without a name are left out. Raises PlaceUnreachableError with the reason in plain words
    when Podman cannot list them."""
    listed = await podman_call(*IMAGES)
    if listed.returncode != 0:
        raise PlaceUnreachableError(
            "Podman could not list the images installed on this computer. Run "
            "`podman --remote=false images` in a terminal to see why, then open this page again."
        )
    names = listed.stdout.decode(errors="replace").split()
    return list(dict.fromkeys(name for name in names if "<none>" not in name))
