"""Template for a new plugin. Copy this package; don't edit it in place.

    cp -r src/api_ingest/plugins/_template src/api_ingest/plugins/<your_plugin>

Packages whose name starts with ``_`` are skipped by discovery, so this one is never served. Its test
(tests/plugins/test_template.py) keeps it working as the framework evolves. See docs/adding-a-plugin.md.
"""

from api_ingest.plugins._template.plugin import TemplatePlugin, TemplateSettings

__all__ = ["TemplatePlugin", "TemplateSettings"]
