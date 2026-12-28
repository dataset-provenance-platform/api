import uuid

from pydantic import Field

from app.core.schemas import Body, ChainView, Schema, UtcTime
from app.core.states import JobState, TrainingMode
from app.modules.own_models.schemas import ModelReference


class JobCreation(Body):
    mode: TrainingMode
    request_ids: list[uuid.UUID] = Field(min_length=1, max_length=5)
    template_id: str = Field(max_length=60)
    model_id: uuid.UUID | None = Field(
        default=None, description="An own model that every owner allowed, for its template only"
    )
    hyperparameters: dict[str, float]


class TemplateView(Schema):
    id: str
    name: str
    version: str
    description: str
    modes: list[str]
    bounds: dict[str, dict[str, float]]
    needs_model: bool


class MetricView(Schema):
    """Aggregate metrics of one epoch or round."""

    step: int
    accuracy: float
    macro_f1: float
    loss: float
    example_count: int
    duration_seconds: float
    client_count: int | None
    # Datasets whose node returned no update in this round.
    missing_datasets: list[str]
    bytes_sent: int | None
    bytes_received: int | None


class ParticipantView(Schema):
    request_id: uuid.UUID
    dataset_id: uuid.UUID
    dataset_title: str
    dataset_version_no: int
    owner_pseudonym: str
    status: str


class JobSummary(Schema):
    id: uuid.UUID
    mode: TrainingMode
    state: JobState
    dataset_titles: list[str]
    progress: int
    progress_total: int
    queued_at: UtcTime
    started_at: UtcTime | None
    ended_at: UtcTime | None
    failure_reason: str | None
    own_model: ModelReference | None


class JobView(JobSummary):
    """The job monitor (FR-082)."""

    template_name: str
    template_version: str
    hyperparameters: dict[str, float]
    elapsed_seconds: float
    max_runtime_minutes: int
    participants: list[ParticipantView]
    metrics: list[MetricView]
    chain: list[ChainView]


class DatasetJobView(Schema):
    """A job as the owner of a dataset sees it (FR-085)."""

    id: uuid.UUID
    dataset_id: uuid.UUID
    dataset_title: str
    researcher_pseudonym: str
    mode: TrainingMode
    state: JobState
    started_at: UtcTime | None
    ended_at: UtcTime | None
    own_model: ModelReference | None
