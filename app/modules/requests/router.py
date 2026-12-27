import uuid

from fastapi import APIRouter

from app.core.http import OwnerContext, ResearcherContext
from app.core.pagination import PageNumber
from app.core.schemas import Page
from app.core.states import RequestState
from app.modules.requests.schemas import (
    Decision,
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


@router.get("/incoming", summary="List requests on the caller's datasets")
def incoming(
    context: OwnerContext, page: PageNumber = 1, state: RequestState | None = None
) -> Page[OwnerRequestView]:
    return context.services.requests.incoming(page, state)


@router.get("/incoming/{request_id}", summary="Show a request on an own dataset")
def incoming_request(request_id: uuid.UUID, context: OwnerContext) -> OwnerRequestView:
    requests = context.services.requests
    return requests.owner_view(requests.get_for_owner(request_id))


@router.post("/incoming/{request_id}/decision", summary="Approve or reject a request")
def decide(request_id: uuid.UUID, form: Decision, context: OwnerContext) -> OwnerRequestView:
    requests = context.services.requests
    return requests.owner_view(requests.decide(request_id, form))


@router.post("/incoming/{request_id}/revoke", summary="Revoke an approval")
def revoke(request_id: uuid.UUID, form: Revocation, context: OwnerContext) -> OwnerRequestView:
    requests = context.services.requests
    return requests.owner_view(requests.revoke(request_id, form.reason))
