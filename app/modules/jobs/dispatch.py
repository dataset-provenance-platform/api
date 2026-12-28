import uuid
from datetime import timedelta
from typing import Any

from app.core.context import Context
from app.core.hashing import chain_id
from app.core.sealing import CannotOpen
from app.core.security import JobGrant
from app.core.states import JobState, RequestState, TrainingMode, move
from app.integrations.chain import ChainUnavailable
from app.integrations.nodes import NodeJobMissing, NodeRefused, NodeUnreachable
from app.integrations.training import TrainingServiceRefused, TrainingServiceUnavailable
from app.modules.audit.actions import Action
from app.modules.jobs.models import TrainingJob, TrainingJobRequest, TrainingMetric
from app.modules.jobs.repository import JobRepository
from app.modules.jobs.service import FL_MINIMUM
from app.modules.nodes.models import OwnerNode
from app.modules.notifications.events import Event
from app.modules.own_models.package import BadPackage
from app.modules.requests.models import AccessRequest


class NotReady(Exception):
    """Something the job needs does not respond. The job stays Queued and is tried again."""


class CannotRun(Exception):
    """The job may not or cannot run. It becomes Failed."""


class JobRunner:
    """Starts queued jobs, follows running ones and stops ended ones. Used by the worker."""

    def __init__(self, context: Context) -> None:
        self._context = context
        self._container = context.container
        self._jobs = JobRepository(context.session)

    # Dispatch

    def dispatchable(self) -> list[uuid.UUID]:
        """Queued jobs in arrival order, with at most one job per node (FR-081)."""
        ready, busy = [], self._jobs.busy_nodes()
        for job in self._jobs.queued():
            if job.next_dispatch_at and self._context.now < job.next_dispatch_at:
                continue
            nodes = {item.node_id for item in self._jobs.participants(job.id)}
            if not nodes & busy:
                ready.append(job.id)
            busy |= nodes
        return ready

    def dispatch(self, job_id: uuid.UUID) -> None:
        job = self._jobs.lock_in_state(job_id, JobState.QUEUED)
        if job is None:
            return
        participants = list(self._jobs.participants(job.id))
        try:
            self._authorize(job, participants)
            self._require_reachable(participants)
            if job.mode is TrainingMode.C2D:
                started = self._start_c2d(job, participants[0])
            else:
                started = self._start_fl(job, participants)
        except NotReady as problem:
            self._postpone(job, str(problem))
        except CannotRun as problem:
            self._context.services.jobs.finish(job, JobState.FAILED, str(problem))
        else:
            self._mark_running(job, started)

    def _authorize(self, job: TrainingJob, participants: list[TrainingJobRequest]) -> None:
        """Repeat the approval checks immediately before the job starts (FR-080)."""
        services, chain = self._context.services, self._container.chain
        model = services.own_models.get(job.own_model_id) if job.own_model_id else None
        for item in participants:
            request = services.requests.get(item.request_id)
            title = services.datasets.version(request.dataset_version_id).title
            if request.state is not RequestState.APPROVED:
                self._refuse(job, f"the request for “{title}” is {request.state}")
            if not services.datasets.is_available(services.datasets.get(request.dataset_id)):
                self._refuse(job, f"“{title}” is no longer available")
            if services.nodes.get(item.node_id).is_deactivated:
                self._refuse(job, f"the node that holds “{title}” is deactivated")
            key = chain_id(request.id)
            try:
                approved = chain.is_approved(key)
                allowed = model is None or chain.is_model_approved(key, model.fingerprint)
            except ChainUnavailable as error:
                raise NotReady("the blockchain does not respond") from error
            if not approved:
                self._refuse(job, f"the blockchain does not confirm the approval for “{title}”")
            if not allowed:
                self._refuse(job, f"the blockchain does not confirm your model for “{title}”")

    def _refuse(self, job: TrainingJob, reason: str) -> None:
        self._context.services.audit.record(
            Action.JOB_REFUSED,
            outcome="Refused",
            actor_pseudonym=self._context.services.accounts.pseudonym(job.researcher_id),
            target=str(job.id),
            reason=reason,
            mode=job.mode,
        )
        raise CannotRun(reason)

    def _require_reachable(self, participants: list[TrainingJobRequest]) -> None:
        nodes = self._context.services.nodes
        for item in participants:
            node = nodes.get(item.node_id)
            if not nodes.check(node):
                item.participant_status = "Node does not respond"
                raise NotReady("a data-owner node does not respond")

    def _start_c2d(
        self, job: TrainingJob, participant: TrainingJobRequest
    ) -> list[TrainingJobRequest]:
        node = self._context.services.nodes.get(participant.node_id)
        address = self._context.services.nodes.address(node)
        try:
            self._container.nodes.start_c2d(address, self._order(job, participant))
        except NodeRefused as error:
            participant.participant_status = f"Refused: {error}"[:300]
            raise CannotRun(f"the node refused the job ({error})") from error
        except (NodeUnreachable, NodeJobMissing) as error:
            raise NotReady("the data-owner node does not respond") from error
        return [participant]

    def _start_fl(
        self, job: TrainingJob, participants: list[TrainingJobRequest]
    ) -> list[TrainingJobRequest]:
        """Start the aggregation server first, then each node's client (FR-094)."""
        services = self._context.services
        labels = services.datasets.version(
            services.requests.get(participants[0].request_id).dataset_version_id
        ).label_names
        aggregation = self._container.aggregation
        order = {
            "jobId": str(job.id),
            "rounds": job.hyperparameters["rounds"],
            "clients": len(participants),
            "roundTimeoutSeconds": self._context.settings.fl_round_timeout_seconds,
            "templateId": job.template_id,
            "hyperparameters": job.hyperparameters,
            "labelNames": sorted(labels),
        }
        try:
            if job.own_model_id:
                key = aggregation.health()["modelKey"]
                order["model"] = services.own_models.order(job.own_model_id, key, str(job.id))
            aggregation.start(order)
        except (TrainingServiceUnavailable, TrainingServiceRefused) as error:
            raise NotReady("the aggregation server is not available") from error

        accepted = []
        for item in participants:
            address = services.nodes.address(services.nodes.get(item.node_id))
            server = {"aggregationServer": self._context.settings.aggregation_flower_address}
            try:
                self._container.nodes.start_fl_client(address, self._order(job, item) | server)
            except (NodeRefused, NodeUnreachable, NodeJobMissing) as error:
                item.participant_status = f"Excluded: {error}"[:300]
                item.stop_pending = isinstance(error, NodeUnreachable)
            else:
                accepted.append(item)
        if len(accepted) < FL_MINIMUM:
            self._abandon(job, accepted)
            raise CannotRun(
                f"only {len(accepted)} of {len(participants)} nodes accepted the job; "
                f"at least {FL_MINIMUM} are needed"
            )
        try:
            self._container.aggregation.begin(job.id, [str(item.request_id) for item in accepted])
        except (TrainingServiceUnavailable, TrainingServiceRefused) as error:
            self._abandon(job, accepted)
            raise CannotRun("the aggregation server stopped") from error
        return accepted

    @staticmethod
    def _abandon(job: TrainingJob, accepted: list[TrainingJobRequest]) -> None:
        job.stop_pending = True
        for item in accepted:
            item.stop_pending = True

    def _order(self, job: TrainingJob, participant: TrainingJobRequest) -> dict[str, Any]:
        """The body of Table 3.5, with a token that is valid for this node and job only."""
        request = self._context.services.requests.get(participant.request_id)
        version = self._context.services.datasets.version(request.dataset_version_id)
        node = self._context.services.nodes.get(participant.node_id)
        assert node.agent_id is not None  # known since the health check before every start
        model = self._sealed_model(job, node)
        grant = JobGrant(
            job_id=job.id,
            request_id=request.id,
            agent_id=node.agent_id,
            dataset_handle=version.dataset_handle,
            template_id=job.template_id,
            hyperparameters=job.hyperparameters,
            model_ref=model["reference"] if model else None,
            result_key=model["resultKey"] if model else None,
        )
        return {
            "jobId": str(job.id),
            "requestId": str(request.id),
            "datasetHandle": version.dataset_handle,
            "templateId": job.template_id,
            "hyperparameters": job.hyperparameters,
            "jobToken": self._container.job_tokens.sign(grant, self._context.now),
        } | ({"model": model} if model else {})

    def _sealed_model(self, job: TrainingJob, node: OwnerNode) -> dict[str, Any] | None:
        """The researcher's own model, encrypted so that only this node can read it (OM-14)."""
        if job.own_model_id is None:
            return None
        services = self._context.services
        # Read again for every job, because a node has a new key after each start.
        key = self._container.nodes.health(services.nodes.address(node)).model_key
        if key is None:
            raise NodeRefused("this node is too old to train own models")
        return services.own_models.order(job.own_model_id, key, str(job.id))

    def _postpone(self, job: TrainingJob, reason: str) -> None:
        """Try again every 60 seconds for 10 minutes, then give up (Table 3.30)."""
        now, settings = self._context.now, self._context.settings
        job.first_dispatch_failure_at = job.first_dispatch_failure_at or now
        waited = (now - job.first_dispatch_failure_at).total_seconds()
        if waited >= settings.dispatch_give_up_seconds:
            minutes = settings.dispatch_give_up_seconds // 60
            self._context.services.jobs.finish(
                job, JobState.FAILED, f"{reason}, after {minutes} minutes of retries"
            )
        else:
            job.next_dispatch_at = now + timedelta(seconds=settings.dispatch_retry_seconds)

    def _mark_running(self, job: TrainingJob, started: list[TrainingJobRequest]) -> None:
        services, now = self._context.services, self._context.now
        move(job, JobState.RUNNING)
        job.started_at = job.last_contact_at = now
        job.first_dispatch_failure_at = job.next_dispatch_at = None
        requests = []
        for item in started:
            item.participant_status = "Training"
            request = services.requests.get(item.request_id)
            requests.append(request)
            self._tell_owner(job, request)
        services.provenance.record_job_event(job, requests, "Started")
        services.jobs.tell_researcher(job, f"Your {job.mode} job is Running.")

    def _tell_owner(self, job: TrainingJob, request: AccessRequest) -> None:
        services = self._context.services
        dataset = services.datasets.get(request.dataset_id)
        title = services.datasets.version(request.dataset_version_id).title
        researcher = services.accounts.pseudonym(job.researcher_id)
        services.notifications.notify(
            dataset.owner_id,
            Event.JOB_STARTED_ON_DATASET,
            f"{researcher} started a {job.mode} job on “{title}”.",
            related_type="dataset",
            related_id=dataset.id,
        )

    # Following running jobs

    def running(self) -> list[uuid.UUID]:
        return list(self._jobs.ids_in_state(JobState.RUNNING))

    def follow(self, job_id: uuid.UUID) -> None:
        job = self._jobs.lock_in_state(job_id, JobState.RUNNING)
        if job is None:
            return
        assert job.started_at is not None
        if self._context.now >= job.started_at + timedelta(minutes=job.max_runtime_minutes):
            self._fail(job, "time limit reached")
        elif job.mode is TrainingMode.C2D:
            self._follow_c2d(job)
        else:
            self._follow_fl(job)

    def _follow_c2d(self, job: TrainingJob) -> None:
        participant = self._jobs.participants(job.id)[0]
        node = self._context.services.nodes.get(participant.node_id)
        address = self._context.services.nodes.address(node)
        try:
            status = self._container.nodes.job_status(address, job.id)
            model = (
                self._container.nodes.model(address, job.id)
                if status.state == JobState.COMPLETED
                else None
            )
        except NodeUnreachable:
            self._lost_contact(job, "the data-owner node stopped responding")
            return
        except (NodeJobMissing, NodeRefused):
            self._fail(job, "the data-owner node restarted and lost the job")
            return
        job.last_contact_at = self._context.now
        for item in status.metrics:
            self._save_metric(
                job,
                item.epoch,
                accuracy=item.accuracy,
                macro_f1=item.macro_f1,
                loss=item.loss,
                example_count=item.example_count,
                duration_seconds=item.duration_seconds,
            )
        job.progress = min(status.current_epoch, job.progress_total)
        if model is not None and status.result is not None:
            participant.participant_status = "Completed"
            self._complete(job, model, status.result | {"safeguards": "None"})
        elif status.state in (JobState.FAILED, JobState.CANCELLED):
            participant.participant_status = "Failed"
            if status.dataset_unavailable:
                self._tell_owner_unavailable(participant)
            self._fail(job, status.failure_reason or "the node stopped the job")

    def _follow_fl(self, job: TrainingJob) -> None:
        try:
            status = self._container.aggregation.status(job.id)
            model = (
                self._container.aggregation.model(job.id)
                if status.state == JobState.COMPLETED
                else None
            )
        except TrainingServiceUnavailable:
            self._lost_contact(job, "the aggregation server stopped")
            return
        except TrainingServiceRefused:
            self._fail(job, "the aggregation server restarted and lost the job")
            return
        job.last_contact_at = self._context.now
        for item in status.metrics:
            self._save_metric(
                job,
                item.round,
                accuracy=item.accuracy,
                macro_f1=item.macro_f1,
                loss=item.loss,
                example_count=item.example_count,
                duration_seconds=item.duration_seconds,
                client_count=len(item.responding_requests),
                responding_requests=item.responding_requests,
                bytes_sent=item.bytes_sent,
                bytes_received=item.bytes_received,
            )
        job.progress = min(status.current_round, job.progress_total)
        if model is not None and status.result is not None:
            for participant in self._jobs.participants(job.id):
                if participant.participant_status == "Training":
                    participant.participant_status = "Completed"
            self._complete(job, model, status.result | {"safeguards": status.safeguards})
        elif status.state in (JobState.FAILED, JobState.CANCELLED):
            reason = status.failure_reason or "the aggregation server stopped the job"
            self._fail(job, self._with_titles(job, reason))

    def _with_titles(self, job: TrainingJob, reason: str) -> str:
        """The aggregation server knows only request IDs. People need the dataset names."""
        for item in self._context.services.jobs.participants(job):
            reason = reason.replace(str(item.request_id), f"“{item.dataset_title}”")
        return reason

    def _save_metric(self, job: TrainingJob, step: int, **values: Any) -> None:
        if any(item.step == step for item in self._jobs.metrics(job.id)):
            return
        self._context.session.add(
            TrainingMetric(job_id=job.id, step=step, recorded_at=self._context.now, **values)
        )
        self._context.session.flush()

    def _complete(self, job: TrainingJob, model: bytes, result: dict[str, Any]) -> None:
        services = self._context.services
        if job.own_model_id:
            try:
                model = services.own_models.open_result(job.own_model_id, model, job.id)
            except (CannotOpen, BadPackage):
                self._fail(job, "the trained model that came back cannot be read")
                return
        job.model_file, job.result_hash = services.results.store_model(job, model)
        job.result, job.progress = result, job.progress_total
        services.jobs.finish(job, JobState.COMPLETED)

    def _fail(self, job: TrainingJob, reason: str) -> None:
        self._context.services.jobs.finish(job, JobState.FAILED, reason)

    def _lost_contact(self, job: TrainingJob, reason: str) -> None:
        """Tolerate a short interruption before the job is given up."""
        since = job.last_contact_at or job.started_at
        assert since is not None
        silence = (self._context.now - since).total_seconds()
        if silence >= self._context.settings.running_grace_seconds:
            self._fail(job, reason)

    def _tell_owner_unavailable(self, participant: TrainingJobRequest) -> None:
        services = self._context.services
        request = services.requests.get(participant.request_id)
        dataset = services.datasets.get(request.dataset_id)
        title = services.datasets.version(request.dataset_version_id).title
        services.notifications.notify(
            dataset.owner_id,
            Event.DATASET_UNAVAILABLE,
            f"A training job failed because “{title}” could not be read on your node.",
            related_type="dataset",
            related_id=dataset.id,
        )

    # Stopping ended jobs (FR-083b, FR-086)

    def to_stop(self) -> list[uuid.UUID]:
        return list(self._jobs.jobs_to_stop())

    def stop(self, job_id: uuid.UUID) -> None:
        """Tell every party to stop, and repeat until each one has answered."""
        job = self._jobs.get(job_id, lock=True)
        if job is None:
            return
        for item in self._jobs.participants(job_id):
            if not item.stop_pending:
                continue
            node = self._context.services.nodes.get(item.node_id)
            try:
                self._container.nodes.cancel(self._context.services.nodes.address(node), job_id)
            except NodeUnreachable:
                continue
            except (NodeJobMissing, NodeRefused):
                pass
            item.stop_pending = False
            if item.participant_status == "Training":
                item.participant_status = "Stopped"
        if job.stop_pending:
            try:
                self._container.aggregation.cancel(job_id)
            except TrainingServiceUnavailable:
                return
            except TrainingServiceRefused:
                pass
            job.stop_pending = False
