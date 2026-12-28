import uuid
from collections.abc import Sequence

from sqlalchemy import Select, exists, or_, select
from sqlalchemy.orm import Session

from app.core.states import OPEN_JOB_STATES, JobState
from app.modules.datasets.models import Dataset
from app.modules.jobs.models import (
    TrainingJob,
    TrainingJobRequest,
    TrainingMetric,
    TrainingTemplate,
)
from app.modules.requests.models import AccessRequest


class JobRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def get(self, job_id: uuid.UUID, *, lock: bool = False) -> TrainingJob | None:
        return self._session.get(TrainingJob, job_id, with_for_update=lock, populate_existing=lock)

    def lock_in_state(self, job_id: uuid.UUID, state: JobState) -> TrainingJob | None:
        """Lock a job for the worker, skipping it when it changed or is being changed."""
        return self._session.scalar(
            select(TrainingJob)
            .where(TrainingJob.id == job_id, TrainingJob.state == state)
            .with_for_update(skip_locked=True)
            .execution_options(populate_existing=True)
        )

    def participants(self, job_id: uuid.UUID) -> Sequence[TrainingJobRequest]:
        return self._session.scalars(
            select(TrainingJobRequest)
            .join(AccessRequest, AccessRequest.id == TrainingJobRequest.request_id)
            .where(TrainingJobRequest.job_id == job_id)
            .order_by(AccessRequest.submitted_at, AccessRequest.id)
        ).all()

    def metrics(self, job_id: uuid.UUID) -> Sequence[TrainingMetric]:
        return self._session.scalars(
            select(TrainingMetric)
            .where(TrainingMetric.job_id == job_id)
            .order_by(TrainingMetric.step)
        ).all()

    def templates(self) -> Sequence[TrainingTemplate]:
        return self._session.scalars(
            select(TrainingTemplate).where(TrainingTemplate.active).order_by(TrainingTemplate.name)
        ).all()

    def template(self, template_id: str) -> TrainingTemplate | None:
        return self._session.get(TrainingTemplate, template_id)

    def ids_in_state(self, state: JobState) -> Sequence[uuid.UUID]:
        return self._session.scalars(
            select(TrainingJob.id).where(TrainingJob.state == state).order_by(TrainingJob.queued_at)
        ).all()

    def queued(self) -> Sequence[TrainingJob]:
        return self._session.scalars(
            select(TrainingJob)
            .where(TrainingJob.state == JobState.QUEUED)
            .order_by(TrainingJob.queued_at, TrainingJob.id)
        ).all()

    def busy_nodes(self) -> set[uuid.UUID]:
        """Nodes with a Running job, or that have not confirmed yet that a job stopped."""
        return set(
            self._session.scalars(
                select(TrainingJobRequest.node_id)
                .join(TrainingJob, TrainingJob.id == TrainingJobRequest.job_id)
                .where(or_(TrainingJob.state == JobState.RUNNING, TrainingJobRequest.stop_pending))
            )
        )

    def jobs_to_stop(self) -> Sequence[uuid.UUID]:
        waiting_node = exists().where(
            TrainingJobRequest.job_id == TrainingJob.id, TrainingJobRequest.stop_pending
        )
        return self._session.scalars(
            select(TrainingJob.id).where(or_(TrainingJob.stop_pending, waiting_node))
        ).all()

    def open_of(self, researcher_id: uuid.UUID) -> Sequence[TrainingJob]:
        return self._session.scalars(
            select(TrainingJob)
            .where(TrainingJob.researcher_id == researcher_id)
            .where(TrainingJob.state.in_(OPEN_JOB_STATES))
            .with_for_update()
        ).all()

    def open_for_model(self, model_id: uuid.UUID) -> bool:
        query = select(TrainingJob.id).where(
            TrainingJob.own_model_id == model_id, TrainingJob.state.in_(OPEN_JOB_STATES)
        )
        return self._session.scalar(query.limit(1)) is not None

    def running_on(self, request_id: uuid.UUID) -> bool:
        query = (
            select(TrainingJob.id)
            .join(TrainingJobRequest, TrainingJobRequest.job_id == TrainingJob.id)
            .where(TrainingJobRequest.request_id == request_id)
            .where(TrainingJob.state == JobState.RUNNING)
            .limit(1)
        )
        return self._session.scalar(query) is not None

    @staticmethod
    def of_researcher(researcher_id: uuid.UUID, state: JobState | None) -> Select:
        query = (
            select(TrainingJob)
            .where(TrainingJob.researcher_id == researcher_id)
            .order_by(TrainingJob.queued_at.desc(), TrainingJob.id)
        )
        return query.where(TrainingJob.state == state) if state else query

    @staticmethod
    def on_datasets(owner_id: uuid.UUID | None, dataset_id: uuid.UUID | None) -> Select:
        """Jobs with the request that links them to a dataset, for owners (FR-085)."""
        query = (
            select(TrainingJob, AccessRequest)
            .join(TrainingJobRequest, TrainingJobRequest.job_id == TrainingJob.id)
            .join(AccessRequest, AccessRequest.id == TrainingJobRequest.request_id)
            .join(Dataset, Dataset.id == AccessRequest.dataset_id)
            .order_by(TrainingJob.queued_at.desc(), TrainingJob.id)
        )
        if owner_id:
            query = query.where(Dataset.owner_id == owner_id)
        if dataset_id:
            query = query.where(Dataset.id == dataset_id)
        return query
