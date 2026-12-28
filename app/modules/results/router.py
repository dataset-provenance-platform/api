import json
import uuid

from fastapi import APIRouter, Response

from app.core.http import ResearcherContext
from app.modules.own_models.router import python_file
from app.modules.results.schemas import ResultView

router = APIRouter(prefix="/jobs/{job_id}/results", tags=["Results"])


@router.get("", summary="Show the results of a Completed job")
def results(job_id: uuid.UUID, context: ResearcherContext) -> ResultView:
    return context.services.results.view(job_id)


@router.get("/model", summary="Download the model parameters file", response_class=Response)
def model(job_id: uuid.UUID, context: ResearcherContext) -> Response:
    return Response(
        context.services.results.download_model(job_id),
        media_type="application/octet-stream",
        headers={"Content-Disposition": f'attachment; filename="model-{job_id}.npz"'},
    )


@router.get("/code", summary="Download PyTorch code for the model file", response_class=Response)
def code(job_id: uuid.UUID, context: ResearcherContext) -> Response:
    return python_file(context.services.results.code(job_id))


@router.get("/metrics", summary="Download the metrics file (JSON)", response_class=Response)
def metrics(job_id: uuid.UUID, context: ResearcherContext) -> Response:
    content = json.dumps(
        context.services.results.download_metrics(job_id), indent=2, ensure_ascii=False
    )
    return Response(
        content,
        media_type="application/json",
        headers={"Content-Disposition": f'attachment; filename="metrics-{job_id}.json"'},
    )
