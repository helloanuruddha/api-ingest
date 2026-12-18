"""Per-request context, carried through ``contextvars`` so it reaches every log line and outbound call
without having to thread it through function arguments."""

from __future__ import annotations

import re
import uuid
from contextvars import ContextVar

request_id_var: ContextVar[str | None] = ContextVar("request_id", default=None)
plugin_var: ContextVar[str | None] = ContextVar("plugin", default=None)
module_var: ContextVar[str | None] = ContextVar("module", default=None)

# Incoming IDs are echoed into logs and response headers, so only accept a safe, bounded charset.
_SAFE_REQUEST_ID = re.compile(r"^[A-Za-z0-9._\-]{1,128}$")


def new_request_id() -> str:
    return uuid.uuid4().hex


def resolve_request_id(incoming: str | None) -> str:
    """Reuse a caller-supplied request ID when it is well-formed, otherwise mint a new one."""
    if incoming and _SAFE_REQUEST_ID.fullmatch(incoming):
        return incoming
    return new_request_id()
