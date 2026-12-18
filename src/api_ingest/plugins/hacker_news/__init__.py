"""Hacker News plugin. Importing this package registers it."""

from api_ingest.plugins.hacker_news.plugin import HackerNewsPlugin, HackerNewsSettings

__all__ = ["HackerNewsPlugin", "HackerNewsSettings"]
