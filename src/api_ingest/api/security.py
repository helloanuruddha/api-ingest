"""API-key authentication for the ``/v1`` routes.

Enabled only when ``APP_API_KEYS`` is set. Several keys can be valid at once, so a key can be rotated
without downtime: add the new key, move callers over, then remove the old one.
"""

from __future__ import annotations

import secrets

from fastapi import Request, Security
from fastapi.security import APIKeyHeader

from api_ingest.core.config import Settings
from api_ingest.core.errors import AuthenticationError

# auto_error=False lets us return our own problem+json 401; the scheme still shows in /docs ("Authorize").
api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False, description="Service API key.")


async def require_api_key(request: Request, api_key: str | None = Security(api_key_header)) -> None:
    settings: Settings = request.app.state.settings
    if not settings.auth_enabled:
        return
    if api_key is None:
        raise AuthenticationError("Send your API key in the X-API-Key header.")
    # Check every key in constant time; stopping at the first match would leak timing information.
    supplied = api_key.encode()
    matches = [secrets.compare_digest(supplied, key.get_secret_value().encode()) for key in settings.api_keys]
    if not any(matches):
        raise AuthenticationError("The API key is not valid.")
