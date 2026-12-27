import uuid

from app.core.schemas import Body, Schema, UtcTime


class EvaluationRequest(Body):
    job_id: uuid.UUID


class ModelScore(Schema):
    accuracy: float
    macro_f1: float
    training_seconds: float
    # FL: model parameters exchanged. Baseline: raw data that had to be copied to one place.
    communication_bytes: int


class EvaluationView(Schema):
    """An FL job next to its centralized baseline, scored on one held-out test set (FR-106)."""

    id: uuid.UUID
    job_id: uuid.UUID
    state: str
    template_id: str
    hyperparameters: dict[str, float]
    federated: ModelScore | None
    baseline: ModelScore | None
    test_examples: int | None
    baseline_training_examples: int | None
    evaluation_dataset: str | None
    failure_reason: str | None
    created_at: UtcTime
    completed_at: UtcTime | None


class CandidateJob(Schema):
    """A Completed FL job that can be compared with a baseline."""

    id: uuid.UUID
    template_id: str
    hyperparameters: dict[str, float]
    client_count: int
    completed_at: UtcTime | None
