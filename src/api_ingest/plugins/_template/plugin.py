"""Plugin definition: identity, settings and modules."""

from __future__ import annotations

from collections.abc import Mapping
from typing import cast

from pydantic import SecretStr

from api_ingest.framework import Plugin, PluginSettings, register_plugin
from api_ingest.plugins._template.modules import ItemsModule


class TemplateSettings(PluginSettings):
    """Read from ``APP_<PLUGIN_NAME>_<FIELD>``, e.g. ``APP_TEMPLATE_API_KEY``.

    Inherited and overridable: base_url, timeout_seconds, max_retries, max_concurrency,
    rate_limit_per_second, cache_ttl_seconds.
    """

    base_url: str = "https://api.example.com/v1"  # TODO
    api_key: SecretStr | None = None  # TODO: remove if the API is public. Never give a secret a default.


@register_plugin
class TemplatePlugin(Plugin):
    name = "template"  # TODO: snake_case; used in URLs, env vars, logs and metrics
    title = "Template"  # TODO: human-readable product name
    description = "TODO: what this product is and what data the plugin exposes."
    homepage = "https://example.com/docs"  # TODO: link to the provider's API docs
    settings_model = TemplateSettings
    modules = (ItemsModule,)

    settings: TemplateSettings

    @classmethod
    def http_headers(cls, settings: PluginSettings) -> Mapping[str, str]:
        """Credentials for every outbound request. The value comes from a K8s Secret via env vars."""
        api_key = cast(TemplateSettings, settings).api_key
        if api_key is None:
            return {}
        return {"Authorization": f"Bearer {api_key.get_secret_value()}"}

    # Optional lifecycle hooks: override startup(), shutdown() or is_ready() if the product needs them.
