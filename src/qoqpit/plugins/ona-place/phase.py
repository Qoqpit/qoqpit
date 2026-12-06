"""Translate Ona's observed and desired phases to the place lifecycle."""

from qoqpit.plugin_api import LifecycleError, Phase

PHASES: dict[str, Phase] = {
    "CREATING": "starting",
    "STARTING": "starting",
    "RUNNING": "running",
    "UPDATING": "running",
    "STOPPING": "stopping",
    "STOPPED": "stopped",
    "DELETING": "deleting",
    "DELETED": "gone",
}


def phase(desired: str, observed: str, failure: list[str]) -> Phase:
    if desired == "DELETED" and observed != "DELETED":
        return "deleting"
    if desired == "STOPPED" and observed in ("CREATING", "STARTING", "RUNNING", "UPDATING"):
        return "stopping"
    if desired == "RUNNING" and observed == "STOPPED" and not failure:
        return "starting"
    if observed not in PHASES:
        raise LifecycleError("Ona returned an unknown environment phase")
    return PHASES[observed]
