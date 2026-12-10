"""What Codex can do, declared once: the endpoint its program reads and what a new or running
session can ask of it."""

import qoqpit.plugin_api as api


def capabilities(login: api.Login) -> api.Capabilities:
    return api.Capabilities(
        terminal=True,
        resume=True,
        reports_state=False,
        login=login,
        workspace_trust_on_start=True,
        endpoint=api.Endpoint(
            provider="openai",
            address="OPENAI_BASE_URL",
            key="OPENAI_API_KEY",
            gateway_suffix="/v1",
        ),
    )
