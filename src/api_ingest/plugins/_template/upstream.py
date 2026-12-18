"""Models of the third-party payloads. TODO: declare only the fields you use.

``ApiClient.get_model`` validates responses against these, so a change on the provider's side becomes a
clean 502 ``upstream_bad_response`` instead of a crash in your business rules.
"""

from __future__ import annotations

from pydantic import BaseModel


class RawItem(BaseModel):
    id: int
    name: str
    value: float | None = None  # TODO: mark fields the provider sometimes omits as optional


class RawItemList(BaseModel):
    items: list[RawItem] = []
