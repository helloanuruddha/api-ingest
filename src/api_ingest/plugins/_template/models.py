"""Public parameter and result models. They become the module's OpenAPI documentation."""

from __future__ import annotations

from pydantic import BaseModel, Field

from api_ingest.core.errors import NotFoundError


class TemplateNotFoundError(NotFoundError):
    """TODO: product-specific errors subclass an AppError, which sets the HTTP status and error code."""

    code = "template_thing_not_found"
    title = "Thing not found"


class ItemsParams(BaseModel):
    """Query parameters. Validated before your module runs; invalid input gets a 422."""

    query: str = Field(min_length=1, max_length=100, description="TODO: describe each parameter.")
    limit: int = Field(default=10, ge=1, le=100)


class Item(BaseModel):
    id: int
    name: str
    value: float | None
    is_notable: bool


class ItemsResult(BaseModel):
    items: list[Item]
    total_value: float
