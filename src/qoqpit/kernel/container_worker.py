"""Reach a session's worker through the container's standard streams."""

import anyio

from qoqpit.kernel.places import PlaceUnreachableError, TerminalProgramMissingError
from qoqpit.kernel.podman_runtime import INSTALL_PODMAN, podman_command
from qoqpit.kernel.ssh_bootstrap import BOOT, CONNECT, await_ready
from qoqpit.kernel.ssh_place import WorkerPlace, ssh_worker
from qoqpit.kernel.ssh_transport import Transport


class ContainerTransport(Transport):
    connection = "the Podman exec connection"
    computer = "the session container"
    worker = "the container worker"
    wait_for_cancel = True
    missing_program_error = TerminalProgramMissingError


class ContainerWorker(WorkerPlace):
    name = "Container on this computer"
    credential_scope = "remote"
    receives_login = True
    connection = ContainerTransport.connection
    computer = ContainerTransport.computer
    description = "the session container"

    def __init__(self, container: str, folder: str, *, place: str | None = None) -> None:
        super().__init__(self._ignore_state)
        self._container = container
        self._place = place or container
        self.folder = folder

    @property
    def id(self) -> str:
        return self._place

    def _ignore_state(self, _id: str, _state: object) -> None:
        """Only the container place reports its health to the kernel."""

    async def _open(self) -> Transport:
        source = await ssh_worker()
        command = podman_command(
            "exec",
            "-i",
            "--",
            self._container,
            "python3",
            "-I",
            "-u",
            "-X",
            "utf8",
            "-c",
            BOOT,
            "container",
            self.folder,
        )
        try:
            transport = await ContainerTransport.open(command, None, private_errors=True)
        except FileNotFoundError as error:
            raise PlaceUnreachableError(INSTALL_PODMAN) from error
        try:
            await await_ready(transport, source, CONNECT, None, lambda _reason: None)
        except BaseException as error:
            with anyio.CancelScope(shield=True):
                await transport.close()
            if isinstance(error, PlaceUnreachableError) and "on the SSH computer" in str(error):
                raise PlaceUnreachableError(
                    str(error).replace("on the SSH computer", "in the session container")
                ) from error
            raise
        return transport
