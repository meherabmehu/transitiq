"""Standard error envelope and exception handlers.

Envelope (docs/api_specification.md, extended with ``request_id``)::

    {"error": {"code": "STRING", "message": "human readable", "details": {...}, "request_id": "..."}}

Responses never contain stack traces, exception class names or internal paths.
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from starlette.exceptions import HTTPException as StarletteHTTPException

logger = logging.getLogger("transitiq.errors")

STATUS_CODES: dict[int, str] = {
    400: "BAD_REQUEST",
    401: "UNAUTHORIZED",
    403: "FORBIDDEN",
    404: "NOT_FOUND",
    405: "METHOD_NOT_ALLOWED",
    409: "CONFLICT",
    413: "PAYLOAD_TOO_LARGE",
    415: "UNSUPPORTED_MEDIA_TYPE",
    422: "VALIDATION_ERROR",
    429: "RATE_LIMITED",
    500: "INTERNAL_ERROR",
    501: "NOT_IMPLEMENTED",
    503: "SERVICE_UNAVAILABLE",
    504: "TIMEOUT",
}

SAFE_INTERNAL_MESSAGE = "An unexpected error occurred. Quote the request_id when reporting it."


class ErrorBody(BaseModel):
    code: str = Field(examples=["NOT_IMPLEMENTED"])
    message: str
    details: dict[str, Any] = Field(default_factory=dict)
    request_id: str | None = None


class ErrorResponse(BaseModel):
    """Standard error envelope returned by every failing endpoint."""

    error: ErrorBody


class AppError(Exception):
    """Application error rendered with the standard envelope."""

    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        details: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details = details or {}
        self.headers = headers


class ServiceNotImplementedError(AppError):
    """Raised by placeholder services of domains that Phase 2B has not implemented."""

    def __init__(self, domain: str, dependency: str, operation: str | None = None) -> None:
        details: dict[str, Any] = {"domain": domain, "dependency": dependency, "phase": "2B"}
        if operation:
            details["operation"] = operation
        super().__init__(
            status_code=501,
            code="NOT_IMPLEMENTED",
            message=f"The '{domain}' capability is not implemented yet: {dependency}.",
            details=details,
        )
        self.domain = domain
        self.dependency = dependency


class PayloadTooLargeError(StarletteHTTPException):
    """Raised while streaming a request body that exceeds the configured limit."""

    def __init__(self, limit: int) -> None:
        super().__init__(status_code=413, detail=f"Request body exceeds {limit} bytes.")
        self.limit = limit


def request_id_of(scope_or_request: Any) -> str | None:
    scope = getattr(scope_or_request, "scope", scope_or_request)
    state = scope.get("state") or {}
    value = state.get("request_id") if isinstance(state, dict) else None
    return value


def error_payload(
    code: str, message: str, details: dict[str, Any] | None = None, request_id: str | None = None
) -> dict[str, Any]:
    return {
        "error": {
            "code": code,
            "message": message,
            "details": details or {},
            "request_id": request_id,
        }
    }


def error_response(
    status_code: int,
    code: str,
    message: str,
    details: dict[str, Any] | None = None,
    request_id: str | None = None,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content=error_payload(code, message, details, request_id),
        headers=headers,
    )


def _sanitize_validation_errors(errors: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Keep location, message and type only; never echo the submitted input back."""
    cleaned = []
    for item in errors:
        cleaned.append(
            {
                "loc": [str(part) for part in item.get("loc", ())],
                "msg": str(item.get("msg", "")),
                "type": str(item.get("type", "")),
            }
        )
    return cleaned


async def _app_error_handler(request: Request, exc: AppError) -> JSONResponse:
    return error_response(
        exc.status_code, exc.code, exc.message, exc.details, request_id_of(request), exc.headers
    )


async def _http_exception_handler(request: Request, exc: StarletteHTTPException) -> JSONResponse:
    code = STATUS_CODES.get(exc.status_code, "HTTP_ERROR")
    detail = exc.detail
    if isinstance(detail, dict):
        message = str(detail.get("message", code))
        details = {k: v for k, v in detail.items() if k != "message"}
    else:
        message = str(detail) if detail else code
        details = {}
    if exc.status_code == 404 and message == "Not Found":
        message = "The requested resource does not exist."
    if exc.status_code == 405 and message == "Method Not Allowed":
        message = "This method is not allowed for the requested resource."
    return error_response(
        exc.status_code, code, message, details, request_id_of(request), getattr(exc, "headers", None)
    )


async def _validation_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    return error_response(
        422,
        "VALIDATION_ERROR",
        "The request is invalid.",
        {"errors": _sanitize_validation_errors(list(exc.errors()))},
        request_id_of(request),
    )


async def _unhandled_handler(request: Request, exc: Exception) -> JSONResponse:
    logger.error(
        "unhandled exception",
        exc_info=(type(exc), exc, exc.__traceback__),
        extra={"request_id": request_id_of(request)},
    )
    return error_response(500, "INTERNAL_ERROR", SAFE_INTERNAL_MESSAGE, None, request_id_of(request))


def install_exception_handlers(app: FastAPI) -> None:
    app.add_exception_handler(AppError, _app_error_handler)  # type: ignore[arg-type]
    app.add_exception_handler(StarletteHTTPException, _http_exception_handler)  # type: ignore[arg-type]
    app.add_exception_handler(RequestValidationError, _validation_handler)  # type: ignore[arg-type]
    app.add_exception_handler(Exception, _unhandled_handler)


#: Reusable OpenAPI ``responses`` entries.
def error_responses(*status_codes: int) -> dict[int | str, dict[str, Any]]:
    return {
        code: {"model": ErrorResponse, "description": STATUS_CODES.get(code, "Error")}
        for code in status_codes
    }
