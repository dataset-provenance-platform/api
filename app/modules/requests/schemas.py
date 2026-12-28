import uuid
from enum import StrEnum

from pydantic import Field

from app.core.schemas import Body, ChainView, Schema, UtcTime
from app.core.states import RequestState, ResearchCategory, TrainingMode
from app.core.text import shared_text
from app.modules.licenses.schemas import LicenseView
from app.modules.own_models.schemas import RequestModelView


class RequestSubmission(Body):
    dataset_id: uuid.UUID
    intended_use: shared_text(100, 2_000)  # type: ignore[valid-type]
    category: ResearchCategory
    training_mode: TrainingMode
    requested_days: int = Field(default=30, ge=7, le=90)
    accept_license: bool
    license_reference: str = Field(
        pattern=r"^[0-9a-f]{64}$", description="Reference of the exact license that was shown"
    )
    model_id: uuid.UUID | None = Field(
        default=None, description="An own model to train. Installed templates need no permission."
    )


class DecisionKind(StrEnum):
    APPROVE = "Approve"
    REJECT = "Reject"


class Decision(Body):
    decision: DecisionKind
    approved_days: int | None = Field(default=None, ge=7, le=90)
    reason: shared_text(20, 500) | None = None  # type: ignore[valid-type]
    # Needed when an approved request names a model of the researcher
    allow_model: bool | None = None
    model_reason: shared_text(20, 500) | None = None  # type: ignore[valid-type]


class ModelQuestion(Body):
    model_id: uuid.UUID


class ModelDecision(Body):
    decision: DecisionKind
    reason: shared_text(20, 500) | None = None  # type: ignore[valid-type]


class Revocation(Body):
    reason: shared_text(20, 500)  # type: ignore[valid-type]


class RequestView(Schema):
    """The part of a request that both sides see. Only pseudonyms name people."""

    id: uuid.UUID
    dataset_id: uuid.UUID
    dataset_title: str
    dataset_version_no: int
    state: RequestState
    category: ResearchCategory
    training_mode: TrainingMode
    intended_use: str
    requested_days: int
    approved_days: int | None
    submitted_at: UtcTime
    decided_at: UtcTime | None
    expires_at: UtcTime | None
    decision_reason: str | None
    chain: ChainView | None
    # Own models of the researcher that this request is about, the newest first
    models: list[RequestModelView]


class ResearcherRequestView(RequestView):
    owner_pseudonym: str
    license: LicenseView
    license_accepted_at: UtcTime
    label_names: list[str]
    can_start_job: bool


class OwnerRequestView(RequestView):
    researcher_pseudonym: str
    accepted_license: str
    license_accepted_at: UtcTime
    can_revoke: bool
