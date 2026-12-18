from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from api_ingest.plugins.hacker_news import rules
from api_ingest.plugins.hacker_news.upstream import Item, User

NOW = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)


def _item(**overrides: object) -> Item:
    fields: dict[str, object] = {
        "id": 1,
        "type": "story",
        "by": "alice",
        "time": int((NOW - timedelta(hours=3)).timestamp()),
        "title": "A story",
        "url": "https://www.example.com/post",
        "score": 101,
        "descendants": 7,
    }
    return Item.model_validate(fields | overrides)


def test_trending_score_decays_with_age() -> None:
    assert rules.trending_score(101, 0) == round(100 / 2**1.8, 4)
    assert rules.trending_score(101, 1) > rules.trending_score(101, 10) > rules.trending_score(101, 100)


def test_trending_score_floors_at_zero() -> None:
    assert rules.trending_score(0, 5) == 0
    assert rules.trending_score(1, -3) == 0  # clock skew can't produce negative ages


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://www.example.com/a", "example.com"),
        ("https://blog.example.co.uk/x?y=1", "blog.example.co.uk"),
        ("http://EXAMPLE.org", "example.org"),
        (None, None),
        ("", None),
        ("not a url", None),
    ],
)
def test_domain_of(url: str | None, expected: str | None) -> None:
    assert rules.domain_of(url) == expected


@pytest.mark.parametrize(
    ("overrides", "kind"),
    [
        ({}, "story"),
        ({"title": "Ask HN: How do you test?"}, "ask"),
        ({"title": "show hn: my side project"}, "show"),
        ({"title": "Launch HN: Acme (YC W26)"}, "launch"),
        ({"type": "job", "title": "Acme is hiring"}, "job"),
        ({"type": "poll"}, "poll"),
    ],
)
def test_kind_of(overrides: dict[str, object], kind: str) -> None:
    assert rules.kind_of(_item(**overrides)) == kind


@pytest.mark.parametrize(
    ("overrides", "listable"),
    [
        ({}, True),
        ({"deleted": True}, False),
        ({"dead": True}, False),
        ({"type": "comment"}, False),
        ({"title": None}, False),
        ({"time": None}, False),
    ],
)
def test_is_listable(overrides: dict[str, object], listable: bool) -> None:
    assert rules.is_listable(_item(**overrides)) is listable


def test_to_story() -> None:
    story = rules.to_story(_item(), NOW, rank=4)
    assert story.rank == 4
    assert story.age_hours == 3.0
    assert story.domain == "example.com"
    assert story.trending_score == rules.trending_score(101, 3.0)
    assert story.discussion_url == "https://news.ycombinator.com/item?id=1"


def test_to_story_defaults_missing_counts() -> None:
    story = rules.to_story(_item(score=None, descendants=None, url=None), NOW)
    assert (story.score, story.comments, story.domain, story.rank) == (0, 0, None, None)


def test_sort_stories() -> None:
    two_days_ago = int((NOW - timedelta(days=2)).timestamp())
    old_popular = rules.to_story(_item(id=1, score=500, descendants=1, time=two_days_ago), NOW, 1)
    fresh = rules.to_story(_item(id=2, score=50, descendants=90), NOW, 2)
    stories = [old_popular, fresh]
    assert [s.id for s in rules.sort_stories(stories, "rank")] == [1, 2]
    assert [s.id for s in rules.sort_stories(stories, "score")] == [1, 2]
    assert [s.id for s in rules.sort_stories(stories, "comments")] == [2, 1]
    assert [s.id for s in rules.sort_stories(stories, "trending")] == [2, 1]


def test_feed_stats() -> None:
    stories = [
        rules.to_story(_item(id=1, score=10, descendants=1), NOW),
        rules.to_story(_item(id=2, score=20, descendants=5, url="https://example.com/b"), NOW),
        rules.to_story(_item(id=3, score=60, descendants=9, url=None, title="Ask HN: x"), NOW),
    ]
    stats = rules.feed_stats(stories)
    assert stats.stories == 3
    assert stats.average_score == 30.0
    assert stats.median_comments == 5.0
    assert [(d.domain, d.stories) for d in stats.top_domains] == [("example.com", 2)]
    assert stats.kinds == {"story": 2, "ask": 1}


def test_feed_stats_empty() -> None:
    stats = rules.feed_stats([])
    assert (stats.stories, stats.average_score, stats.median_comments, stats.top_domains) == (0, None, None, [])


def test_profile() -> None:
    created = NOW - timedelta(days=730)
    profile = rules.profile(User(id="bob", created=int(created.timestamp()), karma=1000), NOW)
    assert profile.account_age_days == 730
    assert profile.karma_per_year == pytest.approx(500.3, abs=0.1)


def test_profile_of_brand_new_account() -> None:
    profile = rules.profile(User(id="new", created=int(NOW.timestamp()), karma=1), NOW)
    assert profile.account_age_days == 0
    assert profile.karma_per_year == 365.2


def test_activity() -> None:
    at = lambda h: int(datetime(2026, 12, 1, h, tzinfo=UTC).timestamp())  # noqa: E731
    items = [
        _item(id=1, time=at(9), score=10),
        _item(id=2, time=at(9), score=30),
        _item(id=3, type="comment", title=None, time=at(14)),
        _item(id=4, type="comment", title=None, time=int(datetime(2026, 12, 2, 14, tzinfo=UTC).timestamp())),
        _item(id=5, type="poll", time=at(20)),
        _item(id=6, deleted=True, time=at(1)),
    ]
    activity = rules.activity(items)
    assert activity.items_analysed == 6
    assert (activity.stories, activity.comments, activity.other) == (2, 2, 1)
    assert activity.total_story_points == 40
    assert activity.average_story_score == 20.0
    assert activity.active_days == 2
    assert activity.busiest_hour_utc == 9  # 9h and 14h tie on two items; earliest wins
    assert activity.first_activity == datetime(2026, 12, 1, 9, tzinfo=UTC)
    assert activity.last_activity == datetime(2026, 12, 2, 14, tzinfo=UTC)


def test_activity_with_nothing_visible() -> None:
    activity = rules.activity([_item(deleted=True)])
    assert (activity.stories, activity.average_story_score, activity.busiest_hour_utc, activity.first_activity) == (
        0,
        None,
        None,
        None,
    )
