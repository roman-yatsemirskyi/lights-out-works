"""The one error type of the service."""
from __future__ import annotations


class ApiError(Exception):
    """A refusal with the HTTP status and error code the specification gives for it.

    The HTTP adapter turns it into ``{"error": {"code": ..., "message": ...}}``.
    The message is human-readable text and never repeats a secret from the request.
    """

    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message

    def body(self) -> dict:
        """The JSON object sent to the client."""
        return {"error": {"code": self.code, "message": self.message}}


def validation_failed(message: str) -> ApiError:
    """422 validation_failed."""
    return ApiError(422, "validation_failed", message)


def unauthenticated() -> ApiError:
    """401 unauthenticated."""
    return ApiError(401, "unauthenticated", "a valid bearer token is required")


def forbidden() -> ApiError:
    """403 forbidden."""
    return ApiError(403, "forbidden", "this caller may not make this call")


def not_found(message: str = "no such resource") -> ApiError:
    """404 not_found."""
    return ApiError(404, "not_found", message)


def conflict(code: str, message: str) -> ApiError:
    """409 with one of the specification's conflict codes."""
    return ApiError(409, code, message)
