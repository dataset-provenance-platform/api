"""One error type and one response format for the whole API."""

from collections.abc import Sequence
from typing import Any


class AppError(Exception):
    """An expected failure with a stable code and a message that is safe to show."""

    status = 400
    code = "bad_request"
    # Set when the service already wrote its own audit entry for this refusal.
    audited = False

    def __init__(
        self,
        message: str,
        *,
        code: str | None = None,
        details: Sequence[dict[str, Any]] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.code = code or type(self).code
        self.details = list(details or [])


class Unauthenticated(AppError):
    status, code = 401, "unauthenticated"


class Forbidden(AppError):
    status, code = 403, "forbidden"


class NotFound(AppError):
    status, code = 404, "not_found"


class Conflict(AppError):
    status, code = 409, "conflict"


class Gone(AppError):
    status, code = 410, "gone"


class Invalid(AppError):
    status, code = 422, "invalid"


class UpstreamUnavailable(AppError):
    status, code = 502, "upstream_unavailable"


class InternalError(AppError):
    status, code = 500, "internal_error"


def field_error(field: str, message: str, *, code: str = "invalid") -> Invalid:
    """A refusal that belongs to one form field."""
    return Invalid(message, code=code, details=[{"field": field, "message": message}])
