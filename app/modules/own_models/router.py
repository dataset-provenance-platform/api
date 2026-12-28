import uuid

from fastapi import APIRouter, Response

from app.core.http import ResearcherContext
from app.core.schemas import Message
from app.modules.own_models.options import OPTIONS
from app.modules.own_models.schemas import (
    DesignBody,
    DesignCheck,
    DesignOptions,
    ModelCreation,
    ModelFacts,
    ModelFromResult,
    ModelView,
)

router = APIRouter(prefix="/models", tags=["Own models"])


@router.get("", summary="List the caller's own models")
def mine(context: ResearcherContext) -> list[ModelFacts]:
    return context.services.own_models.mine()


@router.get("/options", summary="List the layers and settings of a design")
def options(_: ResearcherContext) -> DesignOptions:
    return OPTIONS


@router.post("/check", summary="Check a design without saving it")
def check(form: DesignBody, context: ResearcherContext) -> DesignCheck:
    return context.services.own_models.check(form.design)


@router.post("/code", summary="Write a design as PyTorch code", response_class=Response)
def code_of_design(form: DesignBody, context: ResearcherContext) -> Response:
    return python_file(context.services.own_models.code(form.design))


@router.post("", status_code=201, summary="Save a design as a new model")
def create(form: ModelCreation, context: ResearcherContext) -> ModelFacts:
    models = context.services.own_models
    return models.facts(models.create(form))


@router.post("/from-result", status_code=201, summary="Make a new model from a trained result")
def create_from_result(form: ModelFromResult, context: ResearcherContext) -> ModelFacts:
    models = context.services.own_models
    return models.facts(models.create_from_result(form))


@router.get("/{model_id}", summary="Show one of the caller's own models")
def model(model_id: uuid.UUID, context: ResearcherContext) -> ModelView:
    return context.services.own_models.view(model_id)


@router.get("/{model_id}/design", summary="Download the design (JSON)", response_class=Response)
def design(model_id: uuid.UUID, context: ResearcherContext) -> Response:
    content = context.services.own_models.design(model_id).model_dump_json(by_alias=True, indent=2)
    return Response(
        content,
        media_type="application/json",
        headers={"Content-Disposition": 'attachment; filename="design.json"'},
    )


@router.get("/{model_id}/code", summary="Download the PyTorch code", response_class=Response)
def code(model_id: uuid.UUID, context: ResearcherContext) -> Response:
    models = context.services.own_models
    return python_file(models.code(models.design(model_id)))


@router.post("/{model_id}/delete", summary="Erase the design and weights of a model")
def delete(model_id: uuid.UUID, context: ResearcherContext) -> Message:
    context.services.own_models.delete(model_id)
    return Message(message="The model was deleted.")


def python_file(code: str) -> Response:
    return Response(
        code,
        media_type="text/x-python; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="model.py"'},
    )
