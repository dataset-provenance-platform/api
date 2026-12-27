import uuid

from fastapi import APIRouter, Response

from app.core.csv_export import csv_response
from app.core.http import AdminContext
from app.core.pagination import PageNumber
from app.core.schemas import Page
from app.modules.evaluation.schemas import CandidateJob, EvaluationRequest, EvaluationView

router = APIRouter(prefix="/admin", tags=["Evaluation"])


@router.get("/evaluations/candidates", summary="List FL jobs that can be compared")
def candidates(context: AdminContext) -> list[CandidateJob]:
    return context.services.evaluation.candidates()


@router.get("/evaluations", summary="List baseline comparisons")
def evaluations(context: AdminContext, page: PageNumber = 1) -> Page[EvaluationView]:
    return context.services.evaluation.page(page)


@router.post("/evaluations", status_code=201, summary="Train a centralized baseline")
def start(form: EvaluationRequest, context: AdminContext) -> EvaluationView:
    evaluation = context.services.evaluation
    return evaluation.view(evaluation.request(form.job_id))


@router.get(
    "/evaluations/{evaluation_id}/export",
    summary="Export a comparison (CSV)",
    response_class=Response,
)
def export_comparison(evaluation_id: uuid.UUID, context: AdminContext) -> Response:
    content = context.services.evaluation.comparison_csv(evaluation_id)
    return csv_response("baseline-comparison.csv", content)


@router.get("/exports/requests", summary="Export request counts (CSV)", response_class=Response)
def export_requests(context: AdminContext) -> Response:
    return csv_response("request-outcomes.csv", context.services.evaluation.request_outcomes_csv())


@router.get("/exports/refused-jobs", summary="Export refused jobs (CSV)", response_class=Response)
def export_refused_jobs(context: AdminContext) -> Response:
    return csv_response("refused-jobs.csv", context.services.evaluation.refused_jobs_csv())


@router.get("/exports/transactions", summary="Export transactions (CSV)", response_class=Response)
def export_transactions(context: AdminContext) -> Response:
    return csv_response("transactions.csv", context.services.evaluation.transactions_csv())
