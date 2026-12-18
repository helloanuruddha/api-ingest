"""The plugin framework: what a plugin author imports.

from api_ingest.framework import Module, Plugin, PluginSettings, register_plugin
"""

from api_ingest.framework.plugin import Module, Plugin, PluginSettings
from api_ingest.framework.registry import register_plugin

__all__ = ["Module", "Plugin", "PluginSettings", "register_plugin"]
