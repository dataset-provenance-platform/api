import uuid

from fastapi import APIRouter

from app.core.http import OwnerOrAdminContext, ResearcherContext
from app.core.pagination import PageNumber
from app.core.schemas import Page
from app.core.states import JobState
from app.modules.jobs.schemas import (
    DatasetJobView,
    JobCreation,
    JobSummary,
    JobView,
    TemplateView,
)

router = APIRouter(prefix="/jobs", tags=["Training jobs"])


@router.get("/templates", summary="List the installed training templates")
def templates(context: ResearcherContext) -> list[TemplateView]:
    return [TemplateView.model_validate(item) for item in context.services.jobs.templates()]


@router.post("", status_code=201, summary="Create a training job")
def create(form: JobCreation, context: ResearcherContext) -> JobView:
    jobs = context.services.jobs
    return jobs.view(jobs.create(form).id)


@router.get("", summary="List the caller's own jobs")
def mine(
    context: ResearcherContext, page: PageNumber = 1, state: JobState | None = None
) -> Page[JobSummary]:
    return context.services.jobs.mine(page, state)


@router.get("/on-datasets", summary="List jobs run on the caller's datasets")
def on_datasets(
    context: OwnerOrAdminContext, page: PageNumber = 1, dataset_id: uuid.UUID | None = None
) -> Page[DatasetJobView]:
    return context.services.jobs.on_datasets(dataset_id, page)


@router.get("/{job_id}", summary="Follow a job")
def job(job_id: uuid.UUID, context: ResearcherContext) -> JobView:
    return context.services.jobs.view(job_id)


@router.post("/{job_id}/cancel", summary="Cancel a Queued or Running job")
def cancel(job_id: uuid.UUID, context: ResearcherContext) -> JobView:
    jobs = context.services.jobs
    return jobs.view(jobs.cancel(job_id).id)
