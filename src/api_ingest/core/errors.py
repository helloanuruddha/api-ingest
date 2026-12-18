"""Exception hierarchy.

Every error the service raises on purpose is an ``AppError``. Each class carries its HTTP status and a
stable machine-readable ``code``, so the API layer can render it as RFC 9457 Problem Details without a
long chain of handlers. Plugins raise these (mostly the ``Upstream*`` family) and never build HTTP
responses themselves.
"""

from __future__ import annotations

from typing import Any, ClassVar


class AppError(Exception):
    status_code: ClassVar[int] = 500
    code: ClassVar[str] = "internal_error"
    title: ClassVar[str] = "Internal server error"

    def __init__(self, detail: str | None = None, **extra: Any) -> None:
        self.detail = detail or self.title
        self.extra = extra
        super().__init__(self.detail)


# --- Client errors ---------------------------------------------------------------------------------- #
class NotFoundError(AppError):
    status_code = 404
    code = "not_found"
    title = "Resource not found"


class PluginNotFoundError(NotFoundError):
    code = "plugin_not_found"
    title = "Plugin not found"


class ModuleNotFoundInPluginError(NotFoundError):
    code = "module_not_found"
    title = "Module not found"


class InvalidParametersError(AppError):
    status_code = 422
    code = "invalid_parameters"
    title = "Invalid request parameters"


class AuthenticationError(AppError):
    status_code = 401
    code = "unauthenticated"
    title = "Missing or invalid API key"


# --- Upstream (third-party) errors ------------------------------------------------------------------ #
class UpstreamError(AppError):
    """The third-party API failed in a way we couldn't recover from."""

    status_code = 502
    code = "upstream_error"
    title = "Upstream service error"


class UpstreamTimeoutError(UpstreamError):
    status_code = 504
    code = "upstream_timeout"
    title = "Upstream service timed out"


class UpstreamRateLimitedError(UpstreamError):
    status_code = 503
    code = "upstream_rate_limited"
    title = "Upstream service is rate limiting requests"

    def __init__(self, detail: str | None = None, *, retry_after: float | None = None, **extra: Any) -> None:
        super().__init__(detail, **extra)
        self.retry_after = retry_after


class UpstreamNotFoundError(UpstreamError):
    status_code = 404
    code = "upstream_not_found"
    title = "Resource not found at upstream service"


class UpstreamAuthError(UpstreamError):
    """Our credentials for the third party were rejected.

    That is a server-side problem, so the caller gets a 502, not a 401.
    """

    code = "upstream_auth_error"
    title = "Upstream service rejected our credentials"


class UpstreamBadResponseError(UpstreamError):
    """The upstream answered, but with a payload we couldn't parse or validate."""

    code = "upstream_bad_response"
    title = "Upstream service returned an unexpected response"


# --- Startup / configuration errors (never reach a client) ------------------------------------------ #
class ConfigurationError(Exception):
    """Raised at startup when plugins or settings are invalid. Fail fast; the pod should not become ready."""
