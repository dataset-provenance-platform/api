import uuid

from app.core.schemas import Schema, UtcTime
from app.core.states import JobState, TrainingMode
from app.modules.jobs.schemas import MetricView
from app.modules.licenses.schemas import LicenseView
from app.modules.own_models.schemas import ModelReference


class DatasetLicenseView(Schema):
    dataset_title: str
    dataset_version_no: int
    owner_pseudonym: str
    license: LicenseView


class ResultView(Schema):
    """The results page of a Completed job (FR-102)."""

    job_id: uuid.UUID
    mode: TrainingMode
    state: JobState
    completed_at: UtcTime | None
    accuracy: float
    macro_f1: float
    loss: float
    training_seconds: float
    training_examples: int
    validation_examples: int
    split_seed: int
    communication_bytes: int | None
    safeguards: str
    result_hash: str
    metrics: list[MetricView]
    licenses: list[DatasetLicenseView]
    own_model: ModelReference | None
