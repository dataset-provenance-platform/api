from typing import Annotated

from fastapi import APIRouter, Query, Response

from app.core.csv_export import csv_response, to_csv
from app.core.http import AdminContext
from app.core.pagination import PageNumber
from app.core.schemas import Page
from app.modules.audit.actions import Action
from app.modules.audit.schemas import AuditEntryView, AuditFilter

router = APIRouter(prefix="/admin/audit", tags=["Administration"])

CSV_HEADER = (
    "occurred_at_utc",
    "actor_pseudonym",
    "action",
    "target",
    "outcome",
    "source_ip",
    "reason",
    "correlation_id",
)


class AuditQuery(AuditFilter):
    page: PageNumber = 1


@router.get("", summary="Search the audit log")
def entries(query: Annotated[AuditQuery, Query()], context: AdminContext) -> Page[AuditEntryView]:
    return context.services.audit.page(query, query.page)


@router.get("/actions", summary="List the audited actions")
def actions(context: AdminContext) -> list[str]:
    return [action.value for action in Action]


@router.get("/export", summary="Export the audit log (CSV)", response_class=Response)
def export(filters: Annotated[AuditFilter, Query()], context: AdminContext) -> Response:
    rows = (
        (
            entry.occurred_at,
            entry.actor_pseudonym,
            entry.action,
            entry.target,
            entry.outcome,
            entry.source_ip,
            entry.reason,
            entry.correlation_id,
        )
        for entry in context.services.audit.export(filters)
    )
    return csv_response("audit-log.csv", to_csv(CSV_HEADER, rows))
