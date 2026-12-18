"""Public input and output models of the Hacker News plugin."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from api_ingest.core.errors import NotFoundError
from api_ingest.plugins.hacker_news.upstream import Feed

StoryKind = Literal["story", "ask", "show", "launch", "job", "poll"]


class UserNotFoundError(NotFoundError):
    code = "user_not_found"
    title = "User not found"


# --- Parameters ------------------------------------------------------------------------------------- #
class TopStoriesParams(BaseModel):
    feed: Feed = "top"
    limit: int = Field(default=20, ge=1, le=50, description="How many stories from the head of the feed to scan.")
    min_score: int = Field(default=0, ge=0, description="Drop stories with fewer points.")
    sort: Literal["rank", "trending", "score", "comments"] = Field(
        default="rank", description="'rank' keeps Hacker News' own order."
    )


class UserActivityParams(BaseModel):
    username: str = Field(pattern=r"^[A-Za-z0-9_-]{2,15}$", examples=["pg"])
    limit: int = Field(default=30, ge=1, le=100, description="How many recent submissions to analyse.")


# --- Results ---------------------------------------------------------------------------------------- #
class Story(BaseModel):
    id: int
    rank: int | None = Field(description="Position in the feed (1-based); null outside a feed.")
    title: str
    kind: StoryKind
    url: str | None
    domain: str | None
    author: str | None
    score: int
    comments: int
    posted_at: datetime
    age_hours: float
    trending_score: float = Field(description="Points decayed by age, like the HN front page ranking.")
    discussion_url: str


class DomainCount(BaseModel):
    domain: str
    stories: int


class FeedStats(BaseModel):
    stories: int
    average_score: float | None
    median_comments: float | None
    top_domains: list[DomainCount]
    kinds: dict[str, int]


class TopStories(BaseModel):
    feed: Feed
    scanned: int = Field(description="Items requested from the head of the feed.")
    unavailable: int = Field(description="Items that failed to load or no longer exist.")
    stories: list[Story]
    stats: FeedStats


class Profile(BaseModel):
    username: str
    karma: int
    created_at: datetime
    account_age_days: int
    karma_per_year: float


class Activity(BaseModel):
    items_analysed: int
    stories: int
    comments: int
    other: int
    total_story_points: int
    average_story_score: float | None
    first_activity: datetime | None
    last_activity: datetime | None
    active_days: int = Field(description="Distinct UTC dates with at least one submission.")
    busiest_hour_utc: int | None


class UserActivity(BaseModel):
    profile: Profile
    activity: Activity
    top_stories: list[Story] = Field(description="Up to 5 of the user's best-scoring recent stories.")
    unavailable: int
