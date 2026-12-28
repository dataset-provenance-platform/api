import uuid
from typing import Annotated

from fastapi import APIRouter, Query

from app.core.http import OwnerContext, ResearcherContext
from app.core.pagination import PageNumber
from app.core.schemas import Page
from app.core.states import RequestState
from app.modules.requests.schemas import (
    Decision,
    DecisionKind,
    ModelDecision,
    ModelQuestion,
    OwnerRequestView,
    RequestSubmission,
    ResearcherRequestView,
    Revocation,
)

router = APIRouter(prefix="/requests", tags=["Access requests"])


@router.post("", status_code=201, summary="Request access to a dataset")
def submit(form: RequestSubmission, context: ResearcherContext) -> ResearcherRequestView:
    requests = context.services.requests
    return requests.researcher_view(requests.submit(form))


@router.get("/mine", summary="List the caller's own requests")
def mine(
    context: ResearcherContext, page: PageNumber = 1, state: RequestState | None = None
) -> Page[ResearcherRequestView]:
    return context.services.requests.mine(page, state)


@router.get("/mine/{request_id}", summary="Show one of the caller's own requests")
def own_request(request_id: uuid.UUID, context: ResearcherContext) -> ResearcherRequestView:
    requests = context.services.requests
    return requests.researcher_view(requests.get_own(request_id))


@router.post("/mine/{request_id}/withdraw", summary="Withdraw a Pending request")
def withdraw(request_id: uuid.UUID, context: ResearcherContext) -> ResearcherRequestView:
    requests = context.services.requests
    return requests.researcher_view(requests.withdraw(request_id))


@router.post("/mine/{request_id}/models", summary="Ask to train another own model")
def ask_for_model(
    request_id: uuid.UUID, form: ModelQuestion, context: ResearcherContext
) -> ResearcherRequestView:
    requests = context.services.requests
    request = requests.get_own(request_id, lock=True)
    context.services.model_requests.ask(request, form.model_id)
    return requests.researcher_view(request)


@router.post(
    "/mine/{request_id}/models/{model_id}/withdraw", summary="Withdraw the question about a model"
)
def withdraw_model(
    request_id: uuid.UUID, model_id: uuid.UUID, context: ResearcherContext
) -> ResearcherRequestView:
    requests = context.services.requests
    request = requests.get_own(request_id, lock=True)
    requests.require_decided(request)
    context.services.model_requests.withdraw(request, model_id)
    return requests.researcher_view(request)


@router.get("/incoming", summary="List requests on the caller's datasets")
def incoming(
    context: OwnerContext,
    page: PageNumber = 1,
    state: RequestState | None = None,
    open_model_question: Annotated[
        bool, Query(description="Only requests with a model that the caller has not decided on")
    ] = False,
) -> Page[OwnerRequestView]:
    return context.services.requests.incoming(page, state, open_model_question)


@router.get("/incoming/{request_id}", summary="Show a request on an own dataset")
def incoming_request(request_id: uuid.UUID, context: OwnerContext) -> OwnerRequestView:
    requests = context.services.requests
    return requests.owner_view(requests.get_for_owner(request_id))


@router.post("/incoming/{request_id}/decision", summary="Approve or reject a request")
def decide(request_id: uuid.UUID, form: Decision, context: OwnerContext) -> OwnerRequestView:
    requests = context.services.requests
    return requests.owner_view(requests.decide(request_id, form))


@router.post(
    "/incoming/{request_id}/models/{model_id}/decision", summary="Allow or refuse an own model"
)
def decide_model(
    request_id: uuid.UUID, model_id: uuid.UUID, form: ModelDecision, context: OwnerContext
) -> OwnerRequestView:
    requests = context.services.requests
    request = requests.get_for_owner(request_id, lock=True)
    requests.require_decided(request)
    approve = form.decision is DecisionKind.APPROVE
    context.services.model_requests.decide(request, model_id, approve, form.reason)
    return requests.owner_view(request)


@router.post("/incoming/{request_id}/revoke", summary="Revoke an approval")
def revoke(request_id: uuid.UUID, form: Revocation, context: OwnerContext) -> OwnerRequestView:
    requests = context.services.requests
    return requests.owner_view(requests.revoke(request_id, form.reason))
