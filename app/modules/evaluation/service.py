import uuid

from sqlalchemy import select

from app.core.context import Context
from app.core.csv_export import to_csv
from app.core.errors import Conflict, NotFound
from app.core.pagination import paginate
from app.core.schemas import Page
from app.core.sealing import seal
from app.core.states import JobState, TrainingMode
from app.integrations.training import TrainingServiceRefused, TrainingServiceUnavailable
from app.modules.audit.actions import Action
from app.modules.evaluation.models import BaselineEvaluation
from app.modules.evaluation.schemas import CandidateJob, EvaluationView, ModelScore
from app.modules.jobs.models import TrainingJob
from app.modules.own_models.models import OwnModel
from app.modules.provenance.service import label

COMPARISON_HEADER = (
    "evaluation_id",
    "job_id",
    "approach",
    "accuracy",
    "macro_f1",
    "training_time_seconds",
    "communication_volume_bytes",
    "test_examples",
    "evaluation_dataset",
    "exported_at_utc",
)


class EvaluationService:
    """The centralized baseline and the exports for the evaluation report (FR-105 to 107)."""

    def __init__(self, context: Context) -> None:
        self._context = context
        self._session = context.session

    # Administrator operations

    def candidates(self) -> list[CandidateJob]:
        jobs = self._session.scalars(
            select(TrainingJob)
            .outerjoin(OwnModel, OwnModel.id == TrainingJob.own_model_id)
            .where(TrainingJob.mode == TrainingMode.FL, TrainingJob.state == JobState.COMPLETED)
            # The baseline trains the same model, which its researcher may have deleted.
            .where(OwnModel.deleted_at.is_(None))
            .order_by(TrainingJob.ended_at.desc())
            .limit(50)
        )
        return [
            CandidateJob(
                id=job.id,
                template_id=job.template_id,
                hyperparameters=job.hyperparameters,
                client_count=len(self._context.services.jobs.participants(job)),
                completed_at=job.ended_at,
            )
            for job in jobs
        ]

    def request(self, job_id: uuid.UUID) -> BaselineEvaluation:
        job = self._context.services.jobs.get(job_id)
        if job.mode is not TrainingMode.FL or job.state is not JobState.COMPLETED:
            raise Conflict("Choose a Completed Federated Learning job.", code="job_not_comparable")
        model = self._context.services.own_models.reference(job.own_model_id)
        if model and model.is_deleted:
            raise Conflict("The researcher deleted the model of this job.", code="model_deleted")
        active = select(BaselineEvaluation).where(
            BaselineEvaluation.job_id == job_id,
            BaselineEvaluation.state.in_(("Queued", "Running")),
        )
        if self._session.scalar(active):
            raise Conflict("A baseline for this job is already being trained.")
        evaluation = BaselineEvaluation(
            id=uuid.uuid4(),
            job_id=job_id,
            requested_by=self._context.caller.account_id,
            state="Queued",
            created_at=self._context.now,
        )
        self._session.add(evaluation)
        self._session.flush()
        self._context.services.audit.record(Action.EVALUATION_START, target=str(job_id))
        return evaluation

    def page(self, page: int) -> Page[EvaluationView]:
        query = select(BaselineEvaluation).order_by(BaselineEvaluation.created_at.desc())
        rows, total = paginate(self._session, query, page)
        return Page(items=[self.view(row) for (row,) in rows], page=page, total=total)

    def get(self, evaluation_id: uuid.UUID) -> BaselineEvaluation:
        evaluation = self._session.get(BaselineEvaluation, evaluation_id)
        if evaluation is None:
            raise NotFound("This evaluation does not exist.")
        return evaluation

    def view(self, evaluation: BaselineEvaluation) -> EvaluationView:
        job = self._context.services.jobs.get(evaluation.job_id)
        result = evaluation.result
        return EvaluationView(
            id=evaluation.id,
            job_id=job.id,
            state=evaluation.state,
            template_id=job.template_id,
            hyperparameters=job.hyperparameters,
            federated=ModelScore.model_validate(result["federated"]) if result else None,
            baseline=ModelScore.model_validate(result["baseline"]) if result else None,
            test_examples=result["testExamples"] if result else None,
            baseline_training_examples=result["trainingExamples"] if result else None,
            evaluation_dataset=result["dataset"] if result else None,
            failure_reason=evaluation.failure_reason,
            created_at=evaluation.created_at,
            completed_at=evaluation.completed_at,
        )

    # Exports

    def comparison_csv(self, evaluation_id: uuid.UUID) -> str:
        view = self.view(self.get(evaluation_id))
        if view.federated is None or view.baseline is None:
            raise Conflict("The comparison is not available yet.", code="evaluation_not_completed")
        self._context.services.audit.record(Action.DATA_EXPORT, target="baseline-comparison")
        rows = [
            (
                view.id,
                view.job_id,
                approach,
                score.accuracy,
                score.macro_f1,
                score.training_seconds,
                score.communication_bytes,
                view.test_examples,
                view.evaluation_dataset,
                self._context.now,
            )
            for approach, score in (
                ("Federated Learning", view.federated),
                ("Centralized baseline", view.baseline),
            )
        ]
        return to_csv(COMPARISON_HEADER, rows)

    def request_outcomes_csv(self) -> str:
        self._context.services.audit.record(Action.DATA_EXPORT, target="request-outcomes")
        counts = self._context.services.requests.counts_by_state()
        rows = [(state.value, count, self._context.now) for state, count in counts.items()]
        return to_csv(("outcome", "request_count", "exported_at_utc"), rows)

    def refused_jobs_csv(self) -> str:
        audit = self._context.services.audit
        audit.record(Action.DATA_EXPORT, target="refused-jobs")
        rows = [
            (
                entry.occurred_at,
                entry.actor_pseudonym,
                entry.details.get("mode"),
                entry.reason,
                self._context.now,
            )
            for entry in audit.refusals(Action.JOB_REFUSED)
        ]
        header = ("refused_at_utc", "researcher_pseudonym", "mode", "reason", "exported_at_utc")
        return to_csv(header, rows)

    def transactions_csv(self) -> str:
        self._context.services.audit.record(Action.DATA_EXPORT, target="transactions")
        rows = [
            (
                record.sequence,
                label(record),
                record.transaction_hash,
                record.block_number,
                record.gas_used,
                record.submitted_at,
                record.confirmed_at,
                (record.confirmed_at - record.submitted_at).total_seconds()
                if record.confirmed_at and record.submitted_at
                else None,
                record.retry_count,
                self._context.now,
            )
            for record in self._context.services.provenance.confirmed_records()
        ]
        header = (
            "sequence",
            "event",
            "transaction_hash",
            "block_number",
            "gas_used",
            "submitted_at_utc",
            "confirmed_at_utc",
            "confirmation_time_seconds",
            "retries",
            "exported_at_utc",
        )
        return to_csv(header, rows)

    # Worker operations

    def is_waiting_for_model(self, model_id: uuid.UUID) -> bool:
        query = (
            select(BaselineEvaluation.id)
            .join(TrainingJob, TrainingJob.id == BaselineEvaluation.job_id)
            .where(TrainingJob.own_model_id == model_id)
            .where(BaselineEvaluation.state.in_(("Queued", "Running")))
        )
        return self._session.scalar(query.limit(1)) is not None

    def waiting(self) -> list[uuid.UUID]:
        query = (
            select(BaselineEvaluation.id)
            .where(BaselineEvaluation.state.in_(("Queued", "Running")))
            .order_by(BaselineEvaluation.created_at)
        )
        return list(self._session.scalars(query))

    def advance(self, evaluation_id: uuid.UUID) -> None:
        """Start a queued baseline, or collect the result of a running one."""
        evaluation = self._session.get(BaselineEvaluation, evaluation_id, with_for_update=True)
        assert evaluation is not None
        try:
            if evaluation.state == "Queued":
                self._start(evaluation)
            elif evaluation.state == "Running":
                self._collect(evaluation)
        except TrainingServiceUnavailable:
            waited = (self._context.now - evaluation.created_at).total_seconds()
            if waited >= self._context.settings.dispatch_give_up_seconds:
                self._end(evaluation, "The evaluation environment did not respond.")
        except TrainingServiceRefused as error:
            self._end(evaluation, f"The evaluation environment refused the run: {error}")

    def _start(self, evaluation: BaselineEvaluation) -> None:
        services = self._context.services
        job = services.jobs.get(evaluation.job_id)
        first = services.requests.get(services.jobs.participants(job)[0].request_id)
        labels = services.datasets.version(first.dataset_version_id).label_names
        evaluator, name = self._context.container.evaluator, str(evaluation.id)
        order = {
            "evaluationId": name,
            "templateId": job.template_id,
            "hyperparameters": job.hyperparameters,
            "labelNames": sorted(labels),
            "trainingExamples": (job.result or {})["trainingExamples"],
        }
        trained = services.results.read_model(job)
        if job.own_model_id:
            key = evaluator.health()["modelKey"]
            order["model"] = services.own_models.order(job.own_model_id, key, name)
            trained = seal(key, trained, name)
        evaluator.start(order, trained)
        evaluation.state = "Running"

    def _collect(self, evaluation: BaselineEvaluation) -> None:
        status = self._context.container.evaluator.status(evaluation.id)
        if status.state == "Completed" and status.result:
            job = self._context.services.jobs.get(evaluation.job_id)
            trained = job.result or {}
            evaluation.result = {
                "federated": status.result["federated"]
                | {
                    "trainingSeconds": trained["trainingSeconds"],
                    "communicationBytes": trained["communicationBytes"],
                },
                "baseline": status.result["baseline"],
                "testExamples": status.result["testExamples"],
                "trainingExamples": status.result["trainingExamples"],
                "dataset": status.result["dataset"],
            }
            evaluation.state, evaluation.completed_at = "Completed", self._context.now
        elif status.state == "Failed":
            self._end(evaluation, status.failure_reason or "The baseline run failed.")

    def _end(self, evaluation: BaselineEvaluation, reason: str) -> None:
        evaluation.state, evaluation.failure_reason = "Failed", reason[:500]
        evaluation.completed_at = self._context.now
