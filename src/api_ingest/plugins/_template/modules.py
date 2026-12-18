"""Modules: one class per data set the product offers."""

from __future__ import annotations

from api_ingest.framework import Module
from api_ingest.plugins._template import rules
from api_ingest.plugins._template.models import Item, ItemsParams, ItemsResult, TemplateNotFoundError
from api_ingest.plugins._template.upstream import RawItemList


class ItemsModule(Module[ItemsParams, RawItemList, ItemsResult]):
    name = "items"  # URL slug: /v1/plugins/<plugin>/modules/items
    summary = "TODO: one line for the API docs"
    description = "TODO: what the module returns and which business rules it applies."
    params_model = ItemsParams
    result_model = ItemsResult
    cache_ttl_seconds = 300  # TODO: how fresh must the data be? 0 disables caching.

    async def fetch(self, params: ItemsParams) -> RawItemList:
        """I/O only: call the provider and return its validated payload.

        Retries, timeouts, rate limiting and mapping HTTP errors are handled by ``self.http``.
        """
        raw = await self.http.get_model("/items", RawItemList, params={"q": params.query, "limit": params.limit})
        if not raw.items:
            raise TemplateNotFoundError(f"Nothing matches '{params.query}'.", query=params.query)
        return raw

    def process(self, raw: RawItemList, params: ItemsParams) -> ItemsResult:
        """Pure: normalise the payload and apply business rules. No awaits in here."""
        items = [
            Item(id=i.id, name=i.name.strip(), value=i.value, is_notable=rules.is_notable(i.value))
            for i in raw.items[: params.limit]
        ]
        return ItemsResult(items=items, total_value=sum(i.value or 0 for i in items))
