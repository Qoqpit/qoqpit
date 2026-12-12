"""Why Claude Code takes no waiting message yet, said in the kernel's log once each time the
reason changes, so that a message that keeps waiting can be explained afterwards."""

import logging
from typing import Any

log = logging.getLogger("qoqpit.plugins.claude_code")


def unready(plugin: Any) -> str:
    """Why keys typed now would not reach Claude Code's input box."""
    reasons = (
        (plugin.signed_out, "it is not signed in"),
        (plugin.ended, "it has ended"),
        (plugin.started is None, "it has not reported its start"),
        (plugin.asking, "it asks a question"),
        (plugin.screen is not None, f"its screen shows a {plugin.screen}"),
        (plugin.starting, "it is still starting"),
    )
    return next((why for holds, why in reasons if holds), "its input box is not drawn")


def unconfirmed(plugin: Any) -> str:
    attempt, witness = plugin.input.attempt, plugin.input.witness
    state = "none" if attempt is None else attempt.state
    return f"its transcript has not shown the last message typed (attempt {state}, " + (
        "not seen)" if witness is None else "seen, the transcript not grown since)"
    )


def report(plugin: Any, why: str | None) -> None:
    """Log `why` the first time it holds the queue; None once a message was typed."""
    if why != getattr(plugin, "why", None):
        plugin.why = why
        if why is not None:
            log.info("Claude Code in terminal %s takes no message: %s", plugin.terminal, why)
