import uuid
from collections import Counter

from app.core.context import Context
from app.core.errors import (
    AppError,
    Conflict,
    Forbidden,
    NotFound,
    UpstreamUnavailable,
    field_error,
)
from app.core.hashing import chain_id
from app.core.pagination import paginate
from app.core.schemas import Page
from app.core.states import ChainState, JobState, RequestState, Role, TrainingMode, move
from app.integrations.chain import ChainUnavailable
from app.modules.audit.actions import Action
from app.modules.datasets.models import DatasetVersion
from app.modules.jobs.models import TrainingJob, TrainingJobRequest, TrainingTemplate
from app.modules.jobs.repository import JobRepository
from app.modules.jobs.schemas import (
    DatasetJobView,
    JobCreation,
    JobSummary,
    JobView,
    MetricView,
    ParticipantView,
)
from app.modules.jobs.templates import PARAMETERS
from app.modules.notifications.events import Event
from app.modules.own_models.models import OwnModel
from app.modules.requests.models import AccessRequest

FL_MINIMUM, FL_MAXIMUM = 3, 5


class JobService:
    """Creating, watching and cancelling training jobs (3.2.10). JobRunner runs them."""

    def __init__(self, context: Context) -> None:
        self._context = context
        self._jobs = JobRepository(context.session)

    # Creation

    def templates(self) -> list[TrainingTemplate]:
        return list(self._jobs.templates())

    def create(self, form: JobCreation) -> TrainingJob:
        """Queue a job after every check passes. Each refusal is audited (FR-080, FR-107)."""
        try:
            return self._create(form)
        except AppError as refusal:
            self._context.services.audit.record_refusal(
                Action.JOB_REFUSED,
                reason=refusal.message,
                target=", ".join(str(item) for item in form.request_ids)[:200],
                mode=form.mode,
                code=refusal.code,
            )
            refusal.audited = True
            raise

    def _create(self, form: JobCreation) -> TrainingJob:
        services = self._context.services
        requests = [services.requests.get_own(item) for item in dict.fromkeys(form.request_ids)]
        self._check_request_count(form.mode, len(requests))
        versions = [self._usable_version(request) for request in requests]
        for request, version in zip(requests, versions, strict=True):
            if request.training_mode is not form.mode:
                raise field_error(
                    "requestIds",
                    f"Your request for “{version.title}” was approved for {request.training_mode}.",
                    code="mode_mismatch",
                )
        nodes = [services.datasets.get(request.dataset_id).node_id for request in requests]
        if form.mode is TrainingMode.FL:
            self._check_compatible(nodes, versions)
        template = self._jobs.template(form.template_id)
        if template is None or not template.active or form.mode not in template.modes:
            raise field_error("templateId", "Choose one of the installed training templates.")
        model = self._checked_model(form, template, requests, versions)
        parameters = self._checked_parameters(form, template)
        self._require_on_chain_approval(requests, versions, model)

        job = TrainingJob(
            id=uuid.uuid4(),
            researcher_id=self._context.caller.account_id,
            mode=form.mode,
            template_id=template.id,
            template_version=template.version,
            own_model_id=model.id if model else None,
            hyperparameters=parameters,
            state=JobState.QUEUED,
            progress=0,
            progress_total=int(parameters["epochs" if form.mode is TrainingMode.C2D else "rounds"]),
            max_runtime_minutes=services.admin.max_runtime_minutes(),
            queued_at=self._context.now,
        )
        self._context.session.add(job)
        self._context.session.flush()
        self._context.session.add_all(
            TrainingJobRequest(job_id=job.id, request_id=request.id, node_id=node_id)
            for request, node_id in zip(requests, nodes, strict=True)
        )
        self._context.session.flush()
        return job

    @staticmethod
    def _check_request_count(mode: TrainingMode, count: int) -> None:
        if mode is TrainingMode.C2D and count != 1:
            raise field_error("requestIds", "Choose exactly one approved request.")
        if mode is TrainingMode.FL and not FL_MINIMUM <= count <= FL_MAXIMUM:
            raise field_error(
                "requestIds", f"Choose {FL_MINIMUM} to {FL_MAXIMUM} approved requests."
            )

    def _usable_version(self, request: AccessRequest) -> DatasetVersion:
        """An own, Approved, unexpired request whose decision is confirmed (FR-077a)."""
        services = self._context.services
        version = services.datasets.version(request.dataset_version_id)
        problem = None
        chain = services.provenance.decision_state(request.id)
        if request.state is not RequestState.APPROVED:
            problem = f"is {request.state}"
        elif chain is None or chain.state != ChainState.CONFIRMED:
            problem = "is approved, but the approval is not confirmed on the blockchain yet"
        elif not services.datasets.is_available(services.datasets.get(request.dataset_id)):
            problem = "cannot be used because the dataset is no longer available"
        if problem:
            raise Conflict(
                f"Your request for “{version.title}” {problem}.",
                code="request_not_usable",
                details=[{"field": "requestIds", "message": f"“{version.title}” {problem}."}],
            )
        return version

    @staticmethod
    def _check_compatible(nodes: list[uuid.UUID], versions: list[DatasetVersion]) -> None:
        """FL datasets must be on different nodes and have identical labels (FR-078)."""
        repeated = {node for node, count in Counter(nodes).items() if count > 1}
        same_node = [v.title for v, node in zip(versions, nodes, strict=True) if node in repeated]
        if same_node:
            names = ", ".join(f"“{title}”" for title in same_node)
            raise field_error(
                "requestIds",
                f"These datasets are held on the same node: {names}. Choose one of them.",
                code="same_node",
            )
        expected = sorted(versions[0].label_names)
        different = [v.title for v in versions[1:] if sorted(v.label_names) != expected]
        if different:
            names = ", ".join(f"“{title}”" for title in different)
            raise field_error(
                "requestIds",
                f"{names} and “{versions[0].title}” have different label names.",
                code="different_labels",
            )

    def _checked_model(
        self,
        form: JobCreation,
        template: TrainingTemplate,
        requests: list[AccessRequest],
        versions: list[DatasetVersion],
    ) -> OwnModel | None:
        """The own model of a job. Every owner must have allowed exactly this one (OM-12)."""
        services = self._context.services
        if not template.needs_model:
            if form.model_id:
                raise field_error("modelId", "This template does not use an own model.")
            return None
        if form.model_id is None:
            raise field_error("modelId", "Choose one of your own models.")
        model = services.own_models.get_own(form.model_id, lock=True)
        for request, version in zip(requests, versions, strict=True):
            problem = services.model_requests.problem_with(request, model)
            if problem:
                raise Conflict(
                    f"“{model.name}” cannot be trained on “{version.title}”: {problem}.",
                    code="model_not_usable",
                    details=[{"field": "modelId", "message": f"“{version.title}”: {problem}."}],
                )
        return model

    @staticmethod
    def _checked_parameters(form: JobCreation, template: TrainingTemplate) -> dict[str, float]:
        """Exactly the parameters of the mode, each within the template's bounds (FR-079b)."""
        names = PARAMETERS[form.mode]
        details = [
            {"field": f"hyperparameters.{name}", "message": "This setting is not used here."}
            for name in form.hyperparameters
            if name not in names
        ]
        checked: dict[str, float] = {}
        for name in names:
            bounds, value = template.bounds[name], form.hyperparameters.get(name)
            whole = name != "learningRate"
            if (
                value is None
                or not bounds["minimum"] <= value <= bounds["maximum"]
                or (whole and value != int(value))
            ):
                kind = "a whole number" if whole else "a number"
                details.append(
                    {
                        "field": f"hyperparameters.{name}",
                        "message": f"Enter {kind} from {bounds['minimum']:g} to "
                        f"{bounds['maximum']:g}.",
                    }
                )
            else:
                checked[name] = int(value) if whole else value
        if details:
            error = field_error(details[0]["field"], details[0]["message"])
            error.details = details
            raise error
        return checked

    def _require_on_chain_approval(
        self,
        requests: list[AccessRequest],
        versions: list[DatasetVersion],
        model: OwnModel | None,
    ) -> None:
        chain = self._context.container.chain
        for request, version in zip(requests, versions, strict=True):
            key = chain_id(request.id)
            try:
                approved = chain.is_approved(key)
                allowed = model is None or chain.is_model_approved(key, model.fingerprint)
            except ChainUnavailable as error:
                raise UpstreamUnavailable(
                    "The blockchain cannot be reached, so your approval cannot be checked. "
                    "Try again later.",
                    code="chain_unavailable",
                ) from error
            if not approved:
                raise Forbidden(
                    f"The blockchain does not confirm your approval for “{version.title}”.",
                    code="not_approved_on_chain",
                )
            if not allowed:
                raise Forbidden(
                    f"The blockchain does not confirm that your model may be trained on "
                    f"“{version.title}”.",
                    code="model_not_approved_on_chain",
                )

    # Cancelling

    def cancel(self, job_id: uuid.UUID) -> TrainingJob:
        job = self._own(job_id, lock=True)
        if job.state not in (JobState.QUEUED, JobState.RUNNING):
            raise Conflict(f"This job is already {job.state}.", code="job_ended")
        self.finish(job, JobState.CANCELLED)
        return job

    def cancel_all_of(self, researcher_id: uuid.UUID) -> None:
        for job in self._jobs.open_of(researcher_id):
            self.finish(job, JobState.CANCELLED)

    def finish(self, job: TrainingJob, state: JobState, reason: str | None = None) -> None:
        """End a job, record it on-chain and tell the Researcher (FR-084)."""
        services = self._context.services
        was_running = job.state is JobState.RUNNING
        # The state comes first: the database accepts a result only on a Completed job.
        move(job, state)
        job.ended_at, job.failure_reason = self._context.now, reason[:500] if reason else None
        job.next_dispatch_at = None
        participants = self._jobs.participants(job.id)
        if was_running and state is not JobState.COMPLETED:
            job.stop_pending = job.mode is TrainingMode.FL
            for participant in participants:
                participant.stop_pending = True
        requests = [services.requests.get(item.request_id) for item in participants]
        services.provenance.record_job_event(job, requests, state.value)
        suffix = f": {reason}" if reason else "."
        self.tell_researcher(job, f"Your {job.mode} job is {state}{suffix}")

    def tell_researcher(self, job: TrainingJob, message: str) -> None:
        self._context.services.notifications.notify(
            job.researcher_id,
            Event.JOB_STATE,
            message,
            related_type="job",
            related_id=job.id,
        )

    # Reading

    def mine(self, page: int, state: JobState | None) -> Page[JobSummary]:
        query = self._jobs.of_researcher(self._context.caller.account_id, state)
        rows, total = paginate(self._context.session, query, page)
        items = [JobSummary(**self._summary_fields(job)) for (job,) in rows]
        return Page(items=items, page=page, total=total)

    def view(self, job_id: uuid.UUID) -> JobView:
        job = self._own(job_id)
        template = self._jobs.template(job.template_id)
        assert template is not None
        end = job.ended_at or self._context.now
        return JobView(
            **self._summary_fields(job),
            template_name=template.name,
            template_version=job.template_version,
            hyperparameters=job.hyperparameters,
            elapsed_seconds=(end - job.started_at).total_seconds() if job.started_at else 0,
            max_runtime_minutes=job.max_runtime_minutes,
            participants=self.participants(job),
            metrics=self.metrics(job),
            chain=self._context.services.provenance.job_states(job.id),
        )

    def on_datasets(self, dataset_id: uuid.UUID | None, page: int) -> Page[DatasetJobView]:
        """Jobs run on the caller's datasets, or on all datasets for an Administrator."""
        services, caller = self._context.services, self._context.caller
        owner_id = None if caller.role is Role.ADMIN else caller.account_id
        rows, total = paginate(
            self._context.session, self._jobs.on_datasets(owner_id, dataset_id), page
        )
        items = [
            DatasetJobView(
                id=job.id,
                dataset_id=request.dataset_id,
                dataset_title=services.datasets.version(request.dataset_version_id).title,
                researcher_pseudonym=services.accounts.pseudonym(job.researcher_id),
                mode=job.mode,
                state=job.state,
                started_at=job.started_at,
                ended_at=job.ended_at,
                own_model=services.own_models.reference(job.own_model_id),
            )
            for job, request in rows
        ]
        return Page(items=items, page=page, total=total)

    def participants(self, job: TrainingJob) -> list[ParticipantView]:
        services = self._context.services
        views = []
        for item in self._jobs.participants(job.id):
            request = services.requests.get(item.request_id)
            version = services.datasets.version(request.dataset_version_id)
            owner_id = services.datasets.get(request.dataset_id).owner_id
            views.append(
                ParticipantView(
                    request_id=request.id,
                    dataset_id=request.dataset_id,
                    dataset_title=version.title,
                    dataset_version_no=version.version_no,
                    owner_pseudonym=services.accounts.pseudonym(owner_id),
                    status=item.participant_status,
                )
            )
        return views

    def metrics(self, job: TrainingJob) -> list[MetricView]:
        titles = {str(item.request_id): item.dataset_title for item in self.participants(job)}
        return [
            MetricView(
                step=item.step,
                accuracy=item.accuracy,
                macro_f1=item.macro_f1,
                loss=item.loss,
                example_count=item.example_count,
                duration_seconds=item.duration_seconds,
                client_count=item.client_count,
                missing_datasets=[]
                if item.responding_requests is None
                else [
                    title for key, title in titles.items() if key not in item.responding_requests
                ],
                bytes_sent=item.bytes_sent,
                bytes_received=item.bytes_received,
            )
            for item in self._jobs.metrics(job.id)
        ]

    # Used by other features

    def get(self, job_id: uuid.UUID) -> TrainingJob:
        job = self._jobs.get(job_id)
        if job is None:
            raise NotFound("This job does not exist.")
        return job

    def get_own(self, job_id: uuid.UUID) -> TrainingJob:
        return self._own(job_id)

    def has_running(self, request_id: uuid.UUID) -> bool:
        return self._jobs.running_on(request_id)

    def has_open_for_model(self, model_id: uuid.UUID) -> bool:
        return self._jobs.open_for_model(model_id)

    def _own(self, job_id: uuid.UUID, *, lock: bool = False) -> TrainingJob:
        job = self._jobs.get(job_id, lock=lock)
        if job is None:
            raise NotFound("This job does not exist.")
        if job.researcher_id != self._context.caller.account_id:
            raise Forbidden("This job belongs to another Researcher.")
        return job

    def _summary_fields(self, job: TrainingJob) -> dict:
        return {
            "id": job.id,
            "mode": job.mode,
            "state": job.state,
            "dataset_titles": [item.dataset_title for item in self.participants(job)],
            "progress": job.progress,
            "progress_total": job.progress_total,
            "queued_at": job.queued_at,
            "started_at": job.started_at,
            "ended_at": job.ended_at,
            "failure_reason": job.failure_reason,
            "own_model": self._context.services.own_models.reference(job.own_model_id),
        }
