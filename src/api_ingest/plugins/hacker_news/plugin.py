"""Hacker News plugin definition."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime

from pydantic import Field

from api_ingest.framework import Plugin, PluginSettings, register_plugin
from api_ingest.framework.cache import Cache
from api_ingest.framework.http import ApiClient
from api_ingest.plugins.hacker_news.modules import TopStoriesModule, UserActivityModule
from api_ingest.plugins.hacker_news.upstream import HackerNewsApi


class HackerNewsSettings(PluginSettings):
    """Environment variables: ``APP_HACKER_NEWS_<FIELD>``."""

    base_url: str = "https://hacker-news.firebaseio.com/v0"
    # One request per story, so allow more parallelism than usual. The API has no published rate limit.
    max_concurrency: int = Field(default=16, ge=1, le=200)
    item_cache_ttl_seconds: int = Field(default=300, ge=0, description="Per-item cache, shared by modules.")


def _utc_now() -> datetime:
    return datetime.now(UTC)


@register_plugin
class HackerNewsPlugin(Plugin):
    name = "hacker_news"
    title = "Hacker News"
    description = "Stories and user activity from the public Hacker News API (no API key required)."
    homepage = "https://github.com/HackerNews/API"
    settings_model = HackerNewsSettings
    modules = (TopStoriesModule, UserActivityModule)

    settings: HackerNewsSettings

    def __init__(self, settings: PluginSettings, http: ApiClient, cache: Cache) -> None:
        super().__init__(settings, http, cache)
        self.api = HackerNewsApi(http, cache, self.settings.item_cache_ttl_seconds)
        # Injectable clock, so story ages and trending scores are deterministic in tests.
        self.clock: Callable[[], datetime] = _utc_now
