"""Use the local Podman executable without exposing its diagnostic output."""

import subprocess

import anyio

from qoqpit.kernel.places import PlaceUnreachableError
from qoqpit.kernel.processes import run_process

DEFAULT_IMAGE = "localhost/qoqpit-session:latest"
COMMAND_TIME = 10
ROOTLESS = ("info", "--format", "{{.Host.Security.Rootless}}")
INSTALL_PODMAN = "Install Podman on this computer to use the container place."


def podman_command(*args: str) -> tuple[str, ...]:
    return ("podman", "--remote=false", *args)


async def podman_call(*args: str) -> subprocess.CompletedProcess[bytes]:
    try:
        with anyio.fail_after(COMMAND_TIME):
            return await run_process(
                podman_command(*args), stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL
            )
    except FileNotFoundError as error:
        raise PlaceUnreachableError(INSTALL_PODMAN) from error
    except TimeoutError as error:
        raise PlaceUnreachableError(
            "Check why local Podman is not responding with `podman --remote=false info`."
        ) from error
    except OSError as error:
        raise PlaceUnreachableError(
            "Check that the local Podman executable can run with `podman --remote=false info`."
        ) from error


async def require_image(image: str) -> None:
    info = await podman_call(*ROOTLESS)
    if info.returncode != 0 or info.stdout.strip() not in (b"true", b"false"):
        raise PlaceUnreachableError(
            "Check rootless Podman with `podman --remote=false info` on this computer."
        )
    if info.stdout.strip() == b"false":
        raise PlaceUnreachableError(
            "Run Qoqpit as an unprivileged user and verify with `podman --remote=false info`."
        )
    exists = await podman_call("image", "exists", "--", image)
    if exists.returncode == 1:
        reason = (
            "Build the missing session image with "
            "`podman build -t localhost/qoqpit-session:latest -f Containerfile .`."
            if image == DEFAULT_IMAGE
            else "Select an installed session image from `podman --remote=false images`."
        )
        raise PlaceUnreachableError(reason)
    if exists.returncode != 0:
        raise PlaceUnreachableError(
            "Check local image storage with `podman --remote=false images`."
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
