"""The HTTP application: routes, error format and correlation IDs."""

import logging
import time
from collections.abc import Awaitable, Callable
from typing import Any

from fastapi import APIRouter, FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, InterfaceError, OperationalError, SQLAlchemyError
from starlette.exceptions import HTTPException

from app.core.config import get_settings
from app.core.context import Container, build_container
from app.core.errors import AppError
from app.core.http import new_correlation_id, roles_of
from app.core.schemas import ErrorBody
from app.core.validation import explain
from app.modules.accounts.router import router as accounts
from app.modules.admin.router import router as admin
from app.modules.audit.actions import Action
from app.modules.audit.router import router as audit
from app.modules.catalog.router import router as catalog
from app.modules.datasets.router import router as datasets
from app.modules.evaluation.router import router as evaluation
from app.modules.identity.router import router as identity
from app.modules.jobs.router import router as jobs
from app.modules.licenses.router import router as licenses
from app.modules.nodes.router import router as nodes
from app.modules.notifications.router import router as notifications
from app.modules.own_models.router import router as own_models
from app.modules.provenance.router import router as provenance
from app.modules.requests.router import router as requests
from app.modules.results.router import router as results

logger = logging.getLogger("app.http")

# The largest body holds the starting weights of a model in Base64 (OM-05).
MAX_BODY_BYTES = 30_000_000

ERRORS: dict[int | str, dict[str, Any]] = {
    400: {"model": ErrorBody, "description": "The request could not be read"},
    401: {"model": ErrorBody, "description": "Not signed in, or the session has ended"},
    403: {"model": ErrorBody, "description": "Not permitted for this role or caller"},
    404: {"model": ErrorBody, "description": "Not found"},
    409: {"model": ErrorBody, "description": "Not possible in the current state"},
    422: {"model": ErrorBody, "description": "A field is missing or out of range"},
    500: {"model": ErrorBody, "description": "Unexpected error"},
}

health = APIRouter(tags=["Health"])


@health.get("/health", summary="Show whether the API and its database work")
def check_health(request: Request) -> dict[str, str]:
    container: Container = request.app.state.container
    try:
        with container.sessions() as session:
            session.execute(text("SELECT 1"))
    except (SQLAlchemyError, OSError):
        return {"api": "Reachable", "database": "Unreachable"}
    return {"api": "Reachable", "database": "Reachable"}


def create_app(container: Container | None = None) -> FastAPI:
    app = describe_api()
    app.state.container = container or build_container(get_settings())
    logging.basicConfig(level=app.state.container.settings.log_level)
    return app


def describe_api() -> FastAPI:
    """The routes and their documentation, without any connection to other services."""
    app = FastAPI(
        title="Dataset Provenance and Licensing Platform API",
        version="1.0.0",
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
        redoc_url=None,
        responses=ERRORS,
    )
    for router in (
        health,
        accounts,
        catalog,
        datasets,
        nodes,
        licenses,
        requests,
        own_models,
        jobs,
        results,
        provenance,
        notifications,
        admin,
        identity,
        audit,
        evaluation,
    ):
        _document_permissions(router)
        app.include_router(router, prefix="/api")
    app.middleware("http")(_trace)
    app.add_exception_handler(AppError, _app_error)
    app.add_exception_handler(RequestValidationError, _validation_error)
    app.add_exception_handler(HTTPException, _http_error)
    app.add_exception_handler(Exception, _unexpected_error)
    return app


def _document_permissions(router: APIRouter) -> None:
    """State in the API documentation who may call each operation."""
    for route in router.routes:
        if isinstance(route, APIRoute):
            roles = roles_of(route.dependant)
            rule = f"Permitted for: {', '.join(roles)}." if roles else "Needs no sign-in."
            route.description = f"{route.description}\n\n{rule}".strip()


async def _trace(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
    """Give each request a correlation ID and log it without its body or query."""
    request.state.correlation_id = new_correlation_id()
    started = time.perf_counter()
    size = request.headers.get("content-length", "0")
    if size.isdecimal() and int(size) > MAX_BODY_BYTES:
        response: Response = _body(request, 413, "too_large", "This is too much data.", [])
    else:
        response = await call_next(request)
    response.headers["X-Correlation-Id"] = request.state.correlation_id
    response.headers["X-Content-Type-Options"] = "nosniff"
    # Answers differ per user, so no cache may keep them.
    response.headers.setdefault("Cache-Control", "no-store")
    logger.info(
        "%s %s %s %.0fms %s",
        request.method,
        request.url.path,
        response.status_code,
        (time.perf_counter() - started) * 1000,
        request.state.correlation_id,
    )
    return response


def _body(
    request: Request, status: int, code: str, message: str, details: list[dict[str, Any]]
) -> JSONResponse:
    correlation_id = getattr(request.state, "correlation_id", new_correlation_id())
    return JSONResponse(
        {
            "code": code,
            "message": message,
            "details": details,
            "correlationId": correlation_id,
        },
        status_code=status,
    )


def _app_error(request: Request, error: Exception) -> JSONResponse:
    assert isinstance(error, AppError)
    if error.status == 403 and not error.audited:
        _audit_refusal(request, error)
    return _body(request, error.status, error.code, error.message, error.details)


def _audit_refusal(request: Request, error: AppError) -> None:
    """Record a refused operation (FR-010)."""
    container: Container = request.app.state.container
    try:
        with container.context(
            actor=getattr(request.state, "actor", None),
            source_ip=request.client.host if request.client else None,
            correlation_id=request.state.correlation_id,
        ) as context:
            context.services.audit.record(
                Action.OPERATION_REFUSED,
                outcome="Refused",
                target=f"{request.method} {request.url.path}"[:200],
                reason=error.message,
            )
    except SQLAlchemyError:
        logger.exception("Could not audit a refused operation")


def _validation_error(request: Request, error: Exception) -> JSONResponse:
    assert isinstance(error, RequestValidationError)
    details = [explain(item) for item in error.errors()]
    return _body(request, 422, "invalid", "Check the highlighted fields.", details)


def _http_error(request: Request, error: Exception) -> JSONResponse:
    assert isinstance(error, HTTPException)
    codes = {404: "not_found", 405: "method_not_allowed"}
    code = codes.get(error.status_code, "bad_request")
    return _body(request, error.status_code, code, str(error.detail), [])


def _is_database_outage(error: Exception) -> bool:
    if isinstance(error, OperationalError | InterfaceError):
        return True
    return isinstance(error, DBAPIError) and error.connection_invalidated


def _unexpected_error(request: Request, error: Exception) -> JSONResponse:
    logger.error("Unexpected error %s", request.state.correlation_id, exc_info=error)
    if _is_database_outage(error):
        message = "The database does not respond. Try again later."
        return _body(request, 503, "database_unavailable", message, [])
    message = "Something went wrong. Try again, or give an Administrator the reference."
    return _body(request, 500, "internal_error", message, [])
