"""What Claude Code can do, declared once: the endpoint its program reads and what a new or
running session can ask of it."""

import qoqpit.plugin_api as api


def capabilities(
    login: api.Login,
    models: api.ModelReader,
    changes: api.Changes,
    one_shot: api.OneShot,
    start: api.StartChoices,
) -> api.Capabilities:
    return api.Capabilities(
        terminal=True,
        resume=True,
        reports_state=True,
        login=login,
        workspace_trust_on_start=True,
        model_reader=models,
        changes=changes,
        one_shot=one_shot,
        start=start,
        endpoint=api.Endpoint(
            provider="anthropic",
            address="ANTHROPIC_BASE_URL",
            key="ANTHROPIC_API_KEY",
            gateway_key="ANTHROPIC_AUTH_TOKEN",
        ),
    )
