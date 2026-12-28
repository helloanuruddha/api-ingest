"""Hacker News Firebase API: payload models and a small gateway (https://github.com/HackerNews/API).

The API is built for fan-out: a feed is a list of IDs, and every story is a separate request. The
gateway hides that. It fetches items concurrently (bounded by the plugin's HTTP concurrency limit), caches
each item on its own so modules share them, and tolerates partial failure.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel

from api_ingest.core.errors import UpstreamError
from api_ingest.framework.cache import Cache
from api_ingest.framework.http import ApiClient

logger = logging.getLogger(__name__)

Feed = Literal["top", "best", "new", "ask", "show"]


class Item(BaseModel):
    id: int
    type: Literal["story", "comment", "job", "poll", "pollopt"]
    by: str | None = None
    time: int | None = None  # Unix seconds
    title: str | None = None
    url: str | None = None
    text: str | None = None
    score: int | None = None
    descendants: int | None = None  # total comment count
    parent: int | None = None
    deleted: bool = False
    dead: bool = False

    @property
    def visible(self) -> bool:
        return not (self.deleted or self.dead)


class User(BaseModel):
    id: str
    created: int
    karma: int
    submitted: list[int] = []  # newest first


@dataclass(frozen=True, slots=True)
class ItemBatch:
    items: list[Item]
    failed: int  # items that failed to load; a later request may succeed
    missing: int  # items that no longer exist; retrying won't help

    @property
    def unavailable(self) -> int:
        return self.failed + self.missing


class HackerNewsApi:
    def __init__(self, http: ApiClient, cache: Cache, item_cache_ttl_seconds: int) -> None:
        self._http = http
        self._cache = cache
        self._item_ttl = item_cache_ttl_seconds

    async def get_feed(self, feed: Feed) -> list[int]:
        return await self._http.get_model(f"/{feed}stories.json", list[int])

    async def get_user(self, username: str) -> User | None:
        # The API answers 200 with a literal `null` for unknown users, not a 404.
        return await self._http.get_model(f"/user/{username}.json", User | None)  # type: ignore[arg-type]

    async def get_item(self, item_id: int) -> Item | None:
        key = f"hacker_news:item:{item_id}"
        if (cached := await self._cache.get(key)) is not None:
            return Item.model_validate(cached)
        item: Item | None = await self._http.get_model(f"/item/{item_id}.json", Item | None)  # type: ignore[arg-type]
        if item is not None:
            await self._cache.set(key, item.model_dump(mode="json"), self._item_ttl)
        return item

    async def get_items(self, ids: Sequence[int]) -> ItemBatch:
        """Fetch many items concurrently, keeping their order.

        A failed item is logged and counted, not fatal: 29 stories out of 30 beats an error page. The
        batch fails only when nothing could be loaded, since that means the upstream itself is down.
        """
        results = await asyncio.gather(*(self.get_item(i) for i in ids), return_exceptions=True)
        items: list[Item] = []
        failures: list[BaseException] = []
        missing = 0
        for item_id, result in zip(ids, results, strict=True):
            if isinstance(result, BaseException):
                if not isinstance(result, UpstreamError):
                    raise result  # a bug, not an upstream problem; don't hide it
                failures.append(result)
                logger.warning("item unavailable", extra={"item_id": item_id, "reason": result.code})
            elif result is None:
                missing += 1
            else:
                items.append(result)

        if failures and not items:
            raise failures[0]
        return ItemBatch(items=items, failed=len(failures), missing=missing)
