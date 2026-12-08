"""Register the configured endpoint as a model source, with its line of the set-up
checklist."""

from qoqpit.plugin_api import MODEL_SOURCES, SETUP, Plugin

from .source import EndpointSource


def setup(plugin: Plugin) -> None:
    source = EndpointSource(plugin)
    plugin.contribute(MODEL_SOURCES, source)
    plugin.contribute(SETUP, source)
