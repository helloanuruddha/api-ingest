"""Business rules for Hacker News data. Pure functions; the current time is always passed in."""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from datetime import UTC, datetime
from statistics import fmean, median
from typing import Final
from urllib.parse import urlsplit

from api_ingest.plugins.hacker_news.models import (
    Activity,
    DomainCount,
    FeedStats,
    Profile,
    Story,
    StoryKind,
)
from api_ingest.plugins.hacker_news.upstream import Item, User

GRAVITY: Final = 1.8  # the exponent popularised by Hacker News' own front-page ranking
DISCUSSION_URL: Final = "https://news.ycombinator.com/item?id={id}"
_TITLE_PREFIXES: Final[tuple[tuple[str, StoryKind], ...]] = (
    ("ask hn:", "ask"),
    ("show hn:", "show"),
    ("launch hn:", "launch"),
)


def trending_score(points: int, age_hours: float, gravity: float = GRAVITY) -> float:
    """Points decay with age: a new story with modest points can outrank an old one with many."""
    decay: float = (max(age_hours, 0.0) + 2) ** gravity
    return round(max(points - 1, 0) / decay, 4)


def domain_of(url: str | None) -> str | None:
    if not url:
        return None
    host = urlsplit(url).hostname
    if not host:
        return None
    return host.removeprefix("www.")


def kind_of(item: Item) -> StoryKind:
    if item.type in ("job", "poll"):
        return item.type
    title = (item.title or "").casefold()
    for prefix, kind in _TITLE_PREFIXES:
        if title.startswith(prefix):
            return kind
    return "story"


def is_listable(item: Item) -> bool:
    """Stories, jobs and polls that are still visible and have a title (comments and deleted items are not)."""
    return item.visible and item.type in ("story", "job", "poll") and bool(item.title) and item.time is not None


def to_story(item: Item, now: datetime, rank: int | None = None) -> Story:
    posted_at = datetime.fromtimestamp(item.time or 0, tz=UTC)
    age_hours = round(max((now - posted_at).total_seconds(), 0) / 3600, 2)
    score = item.score or 0
    return Story(
        id=item.id,
        rank=rank,
        title=item.title or "",
        kind=kind_of(item),
        url=item.url,
        domain=domain_of(item.url),
        author=item.by,
        score=score,
        comments=item.descendants or 0,
        posted_at=posted_at,
        age_hours=age_hours,
        trending_score=trending_score(score, age_hours),
        discussion_url=DISCUSSION_URL.format(id=item.id),
    )


def sort_stories(stories: list[Story], by: str) -> list[Story]:
    if by == "rank":
        return stories
    key = {
        "trending": lambda s: s.trending_score,
        "score": lambda s: s.score,
        "comments": lambda s: s.comments,
    }[by]
    return sorted(stories, key=key, reverse=True)  # sorted() is stable: ties keep feed order


def feed_stats(stories: Sequence[Story], top_domains: int = 5) -> FeedStats:
    domains = Counter(s.domain for s in stories if s.domain)
    return FeedStats(
        stories=len(stories),
        average_score=round(fmean(s.score for s in stories), 1) if stories else None,
        median_comments=float(median(s.comments for s in stories)) if stories else None,
        top_domains=[DomainCount(domain=d, stories=n) for d, n in domains.most_common(top_domains)],
        kinds=dict(Counter(s.kind for s in stories)),
    )


def profile(user: User, now: datetime) -> Profile:
    created_at = datetime.fromtimestamp(user.created, tz=UTC)
    age_days = max((now - created_at).days, 0)
    years = max(age_days / 365.25, 1 / 365.25)  # avoid dividing by zero for brand-new accounts
    return Profile(
        username=user.id,
        karma=user.karma,
        created_at=created_at,
        account_age_days=age_days,
        karma_per_year=round(user.karma / years, 1),
    )


def activity(items: Sequence[Item]) -> Activity:
    visible = [i for i in items if i.visible and i.time is not None]
    stories = [i for i in visible if i.type == "story"]
    comments = [i for i in visible if i.type == "comment"]
    times = [datetime.fromtimestamp(i.time, tz=UTC) for i in visible if i.time is not None]
    story_points = [i.score or 0 for i in stories]
    hours = Counter(t.hour for t in times)

    return Activity(
        items_analysed=len(items),
        stories=len(stories),
        comments=len(comments),
        other=len(visible) - len(stories) - len(comments),
        total_story_points=sum(story_points),
        average_story_score=round(fmean(story_points), 1) if story_points else None,
        first_activity=min(times) if times else None,
        last_activity=max(times) if times else None,
        active_days=len({t.date() for t in times}),
        # Most frequent hour; ties go to the earliest hour, so the result is deterministic.
        busiest_hour_utc=min(hours, key=lambda h: (-hours[h], h)) if hours else None,
    )
