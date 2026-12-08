"""The public API of sessions' sleep: `kernel.sessions.sleep|wake|draft`."""

from qoqpit.kernel.api.table import ApiModel, Namespace
from qoqpit.kernel.session_methods import SessionId
from qoqpit.kernel.session_records import SessionInfo
from qoqpit.kernel.session_sleep import Sleeps
from qoqpit.kernel.settings import Device


class SessionDraft(ApiModel):
    id: str
    device: Device
    """The device whose message box it is, as its device settings name it."""
    draft: bool
    """Whether the box holds an unsent message of the person's."""


def declare(kernel: Namespace, sleeps: Sleeps) -> None:
    @kernel.method("sessions.sleep", finish_on_disconnect=True)
    async def sleep(params: SessionId) -> SessionInfo:
        """Put a session to sleep once its agent's current work has ended.

        Until then its `sleep` is pending, and `kernel.sessions.wake` withdraws it. Sleeping
        ends the agent's process and keeps the session, its conversation, its notes and its
        place in the list; the automatic resume after a restart leaves it asleep. Refused
        while its agent does not run, and for a session whose agent cannot resume its
        conversation, with the reason, which its chat shows too.
        """
        return await sleeps.ask(params.id)

    @kernel.method("sessions.wake", finish_on_disconnect=True)
    async def wake(params: SessionId) -> SessionInfo:
        """Withdraw a session's pending sleep, or wake a sleeping session.

        A wake starts the agent again in the session's own conversation, as
        `kernel.sessions.resume` does, and gives it the messages it held; refused, with the
        reason, when it cannot be resumed now. Nothing for a session that is awake.
        """
        return await sleeps.wake(params.id)

    @kernel.method("sessions.draft")
    async def draft(params: SessionDraft) -> None:
        """Say whether a device's message box holds an unsent message for a session.

        A session with one does not fall asleep by itself. Kept while the kernel runs; a
        client says it again once it is connected anew.
        """
        sleeps.draft(params.id, params.device, unsent=params.draft)
