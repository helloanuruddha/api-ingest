"""Hacker News modules: ``top-stories`` and ``user-activity``."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING

from api_ingest.framework import Module
from api_ingest.plugins.hacker_news import rules
from api_ingest.plugins.hacker_news.models import (
    TopStories,
    TopStoriesParams,
    UserActivity,
    UserActivityParams,
    UserNotFoundError,
)
from api_ingest.plugins.hacker_news.upstream import ItemBatch, User

if TYPE_CHECKING:
    from api_ingest.plugins.hacker_news.plugin import HackerNewsPlugin


@dataclass(frozen=True, slots=True)
class FeedSnapshot:
    ranked_ids: list[int]
    batch: ItemBatch
    now: datetime


@dataclass(frozen=True, slots=True)
class UserSnapshot:
    user: User
    batch: ItemBatch
    now: datetime


class TopStoriesModule(Module[TopStoriesParams, FeedSnapshot, TopStories]):
    name = "top-stories"
    summary = "Stories from a Hacker News feed, ranked and summarised"
    description = (
        "Scans the head of a feed (top, best, new, ask, show), drops deleted or low-scoring items, and adds "
        "a time-decayed trending score, story kind and domain. Includes feed statistics such as top domains."
    )
    params_model = TopStoriesParams
    result_model = TopStories
    cache_ttl_seconds = 120  # The front page moves fast

    plugin: HackerNewsPlugin

    async def fetch(self, params: TopStoriesParams) -> FeedSnapshot:
        ids = (await self.plugin.api.get_feed(params.feed))[: params.limit]
        batch = await self.plugin.api.get_items(ids)
        return FeedSnapshot(ranked_ids=ids, batch=batch, now=self.plugin.clock())

    def is_partial(self, raw: FeedSnapshot) -> bool:
        return raw.batch.failed > 0

    def process(self, raw: FeedSnapshot, params: TopStoriesParams) -> TopStories:
        rank_of = {item_id: position for position, item_id in enumerate(raw.ranked_ids, start=1)}
        stories = [
            rules.to_story(item, raw.now, rank=rank_of[item.id])
            for item in raw.batch.items
            if rules.is_listable(item) and (item.score or 0) >= params.min_score
        ]
        stories.sort(key=lambda s: s.rank or 0)
        return TopStories(
            feed=params.feed,
            scanned=len(raw.ranked_ids),
            unavailable=raw.batch.unavailable,
            stories=rules.sort_stories(stories, params.sort),
            stats=rules.feed_stats(stories),
        )


class UserActivityModule(Module[UserActivityParams, UserSnapshot, UserActivity]):
    name = "user-activity"
    summary = "A Hacker News user's profile and recent activity analysis"
    description = (
        "Profile (karma, account age, karma per year) plus an analysis of recent submissions: stories versus "
        "comments, story points, active days, busiest hour, and the best-scoring recent stories."
    )
    params_model = UserActivityParams
    result_model = UserActivity
    cache_ttl_seconds = 600

    plugin: HackerNewsPlugin

    async def fetch(self, params: UserActivityParams) -> UserSnapshot:
        user = await self.plugin.api.get_user(params.username)
        if user is None:
            raise UserNotFoundError(f"Hacker News has no user '{params.username}'.", username=params.username)
        batch = await self.plugin.api.get_items(user.submitted[: params.limit])
        return UserSnapshot(user=user, batch=batch, now=self.plugin.clock())

    def is_partial(self, raw: UserSnapshot) -> bool:
        return raw.batch.failed > 0

    def process(self, raw: UserSnapshot, params: UserActivityParams) -> UserActivity:
        stories = [rules.to_story(item, raw.now) for item in raw.batch.items if rules.is_listable(item)]
        best = sorted(stories, key=lambda s: s.score, reverse=True)[:5]
        return UserActivity(
            profile=rules.profile(raw.user, raw.now),
            activity=rules.activity(raw.batch.items),
            top_stories=best,
            unavailable=raw.batch.unavailable,
        )
