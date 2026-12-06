"""Register the configured endpoint as a model source."""

from qoqpit.plugin_api import MODEL_SOURCES, Plugin

from .source import EndpointSource


def setup(plugin: Plugin) -> None:
    plugin.contribute(MODEL_SOURCES, EndpointSource(plugin))
