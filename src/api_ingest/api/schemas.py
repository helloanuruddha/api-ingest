"""Response models of the public API."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


class ModuleInfo(BaseModel):
    name: str
    summary: str
    description: str
    path: str = Field(description="Endpoint that runs this module.")
    cache_ttl_seconds: int = Field(description="How long results are served from cache.")
    params_schema: dict[str, Any] = Field(description="JSON Schema of the accepted query parameters.")


class PluginInfo(BaseModel):
    name: str
    title: str
    description: str
    homepage: str | None
    modules: list[ModuleInfo]


class ResponseMeta(BaseModel):
    cached: bool = Field(description="True when the result was served from cache.")
    fetched_at: datetime = Field(description="When the data was fetched from the third party.")
    duration_ms: float = Field(description="Time this service spent on the request.")
    request_id: str | None


class ModuleResponse[DataT](BaseModel):
    """Envelope for every module result: the data, the effective parameters, and provenance."""

    plugin: str
    module: str
    params: dict[str, Any] = Field(description="Parameters after validation and defaults.")
    data: DataT
    meta: ResponseMeta
