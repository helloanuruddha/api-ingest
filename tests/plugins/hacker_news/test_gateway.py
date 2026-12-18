from __future__ import annotations

from datetime import UTC, datetime

import pytest

from api_ingest.framework.cache import MemoryCache
from api_ingest.framework.http import ApiClient
from api_ingest.plugins.hacker_news import plugin as plugin_module
from api_ingest.plugins.hacker_news.upstream import HackerNewsApi, Item


async def test_unexpected_errors_are_not_hidden_as_partial_results(monkeypatch: pytest.MonkeyPatch) -> None:
    """Only upstream failures may be skipped; a programming error must surface."""
    http = ApiClient(name="Hacker News", base_url="https://example.test")
    api = HackerNewsApi(http, MemoryCache(), item_cache_ttl_seconds=60)

    async def broken(item_id: int) -> Item | None:
        if item_id == 2:
            raise KeyError("bug")
        return Item(id=item_id, type="story", title="t", time=1)

    monkeypatch.setattr(api, "get_item", broken)
    try:
        with pytest.raises(KeyError):
            await api.get_items([1, 2, 3])
    finally:
        await http.aclose()


def test_default_clock_is_utc_now() -> None:
    now = plugin_module._utc_now()
    assert now.tzinfo is UTC
    assert abs((datetime.now(UTC) - now).total_seconds()) < 5
