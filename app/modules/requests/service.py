import uuid
from collections.abc import Sequence
from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.core.context import Context
from app.core.errors import Conflict, Forbidden, NotFound, field_error
from app.core.pagination import paginate
from app.core.schemas import Page
from app.core.states import OPEN_REQUEST_STATES, ChainState, RequestState, move
from app.modules.datasets.models import Dataset, DatasetVersion
from app.modules.licenses.models import LicenseTemplateVersion
from app.modules.licenses.service import describe as describe_license
from app.modules.notifications.events import Event
from app.modules.requests.models import AccessRequest
from app.modules.requests.schemas import (
    Decision,
    DecisionKind,
    OwnerRequestView,
    RequestSubmission,
    ResearcherRequestView,
)


class RequestService:
    """Access requests and the owner's decisions (3.2.7 and 3.2.8)."""

    def __init__(self, context: Context) -> None:
        self._context = context
        self._session = context.session

    # Researcher operations

    def submit(self, form: RequestSubmission) -> AccessRequest:
        services, caller, now = self._context.services, self._context.caller, self._context.now
        dataset, version = services.datasets.get_available(form.dataset_id)
        if not form.accept_license:
            raise field_error("acceptLicense", "Accept the license to request access.")
        if form.license_reference != version.license.license_reference:
            raise field_error(
                "acceptLicense",
                "The license changed since you opened this page. Read and accept the new version.",
                code="license_changed",
            )
        already_open = Conflict(
            "You already have an open request for this dataset", code="request_open"
        )
        if self.open_request(caller.account_id, dataset.id):
            raise already_open
        request = AccessRequest(
            id=uuid.uuid4(),
            researcher_id=caller.account_id,
            dataset_id=dataset.id,
            dataset_version_id=version.id,
            intended_use=form.intended_use,
            category=form.category,
            training_mode=form.training_mode,
            requested_days=form.requested_days,
            accepted_template_version_id=version.license.template_version_id,
            accepted_license_reference=version.license.license_reference,
            license_accepted_at=now,
            state=RequestState.PENDING,
            submitted_at=now,
        )
        try:
            with self._session.begin_nested():
                self._session.add(request)
        except IntegrityError as error:
            raise already_open from error
        if form.model_id:
            services.model_requests.attach(request, form.model_id)
        with_model = ", to train a model of their own" if form.model_id else ""
        services.notifications.notify(
            dataset.owner_id,
            Event.REQUEST_RECEIVED,
            f"{caller.pseudonym} asks for access to “{version.title}”{with_model}.",
            related_type="request",
            related_id=request.id,
        )
        return request

    def withdraw(self, request_id: uuid.UUID) -> AccessRequest:
        request = self.get_own(request_id, lock=True)
        self._require_pending(request)
        self._withdraw(request)
        return request

    def _withdraw(self, request: AccessRequest) -> None:
        move(request, RequestState.WITHDRAWN)
        self._context.services.model_requests.close_open(request.id)
        dataset = self._context.services.datasets.get(request.dataset_id)
        pseudonym = self._context.services.accounts.pseudonym(request.researcher_id)
        self._context.services.notifications.notify(
            dataset.owner_id,
            Event.REQUEST_WITHDRAWN,
            f"{pseudonym} withdrew their request for “{self._title(request)}”.",
            related_type="request",
            related_id=request.id,
        )

    def mine(self, page: int, state: RequestState | None) -> Page[ResearcherRequestView]:
        query = self._listing(state).where(
            AccessRequest.researcher_id == self._context.caller.account_id
        )
        rows, total = paginate(self._session, query, page)
        items = [self.researcher_view(request) for (request,) in rows]
        return Page(items=items, page=page, total=total)

    # Owner operations

    def incoming(
        self, page: int, state: RequestState | None, open_model_question: bool = False
    ) -> Page[OwnerRequestView]:
        query = (
            self._listing(state)
            .join(Dataset, Dataset.id == AccessRequest.dataset_id)
            .where(Dataset.owner_id == self._context.caller.account_id)
        )
        if open_model_question:
            undecided = self._context.services.model_requests.undecided()
            query = query.where(AccessRequest.id.in_(undecided))
        rows, total = paginate(self._session, query, page)
        items = [self.owner_view(request) for (request,) in rows]
        return Page(items=items, page=page, total=total)

    def decide(self, request_id: uuid.UUID, decision: Decision) -> AccessRequest:
        """Approve or reject a Pending request and queue the on-chain record (FR-061 to 063)."""
        request = self.get_for_owner(request_id, lock=True)
        self._require_pending(request)
        now, models = self._context.now, self._context.services.model_requests
        model = models.waiting(request.id)
        if decision.decision is DecisionKind.APPROVE:
            if model and decision.allow_model is None:
                raise field_error(
                    "allowModel", "Decide whether the researcher may train their own model."
                )
            if model and not decision.allow_model and not decision.model_reason:
                raise field_error("modelReason", "Give a reason of 20 to 500 characters.")
            days = decision.approved_days or request.requested_days
            if days > request.requested_days:
                raise field_error(
                    "approvedDays",
                    f"Choose 7 to {request.requested_days} days, the period that was requested.",
                )
            move(request, RequestState.APPROVED)
            request.approved_days = days
            request.expires_at = now + timedelta(days=days)
            outcome = f"approved your request until {request.expires_at:%d %B %Y}"
        else:
            if not decision.reason:
                raise field_error("reason", "Give a reason of 20 to 500 characters.")
            move(request, RequestState.REJECTED)
            request.decision_reason = decision.reason
            outcome = f"rejected your request. Reason: {decision.reason}"
        request.decided_at = now
        self._context.services.provenance.record_decision(request)
        self._tell_researcher(request, Event.REQUEST_DECIDED, outcome)
        if request.state is RequestState.REJECTED:
            models.close_open(request.id)
        elif model:
            allowed = bool(decision.allow_model)
            models.decide(request, model.own_model_id, allowed, decision.model_reason)
        return request

    def revoke(self, request_id: uuid.UUID, reason: str) -> AccessRequest:
        """End an approval early, unless a job is running on it (FR-067)."""
        request = self.get_for_owner(request_id, lock=True)
        self._expire_if_due(request)
        if request.state is not RequestState.APPROVED:
            raise Conflict(f"This request is {request.state} and cannot be revoked.")
        if self._context.services.jobs.has_running(request.id):
            raise Conflict(
                "A training job is running on this request. Wait until it ends.",
                code="job_running",
            )
        move(request, RequestState.REVOKED)
        self._context.services.model_requests.close_open(request.id)
        request.decision_reason = reason
        self._context.services.provenance.record_decision(request)
        self._tell_researcher(
            request, Event.REQUEST_DECIDED, f"revoked your access. Reason: {reason}"
        )
        return request

    # Rules started by other features or by the worker

    def close_all_for(self, dataset_id: uuid.UUID, title: str) -> None:
        """Close the open requests of a withdrawn dataset (FR-059)."""
        for request in self._open(AccessRequest.dataset_id == dataset_id):
            self._close(request)
            self._context.services.notifications.notify(
                request.researcher_id,
                Event.REQUEST_ENDED,
                f"Your request for “{title}” was closed because the dataset was withdrawn.",
                related_type="request",
                related_id=request.id,
            )

    def close_all_of(self, researcher_id: uuid.UUID) -> None:
        """Withdraw Pending and close Approved requests of a suspended Researcher (FR-112c)."""
        for request in self._open(AccessRequest.researcher_id == researcher_id):
            if request.state is RequestState.PENDING:
                self._withdraw(request)
            else:
                self._close(request)

    def _close(self, request: AccessRequest) -> None:
        was_approved = request.state is RequestState.APPROVED
        move(request, RequestState.CLOSED)
        self._context.services.model_requests.close_open(request.id)
        if was_approved:
            self._context.services.provenance.record_decision(request)

    def expire_due(self) -> None:
        """Expire old Pending requests and finished access periods (FR-058, FR-066)."""
        for request in self._open():
            self._expire_if_due(request)

    def _expire_if_due(self, request: AccessRequest) -> None:
        now = self._context.now
        if request.state is RequestState.PENDING:
            days = self._context.settings.pending_request_days
            if now < request.submitted_at + timedelta(days=days):
                return
            message = f"expired because it was not decided within {days} days"
        elif request.state is RequestState.APPROVED and request.expires_at is not None:
            if now < request.expires_at:
                return
            message = "expired because its access period has ended"
        else:
            return
        move(request, RequestState.EXPIRED)
        self._context.services.model_requests.close_open(request.id)
        self._context.services.notifications.notify(
            request.researcher_id,
            Event.REQUEST_ENDED,
            f"Your request for “{self._title(request)}” {message}.",
            related_type="request",
            related_id=request.id,
        )

    # Lookups used by other features

    def get(self, request_id: uuid.UUID, *, lock: bool = False) -> AccessRequest:
        request = self._session.get(
            AccessRequest, request_id, with_for_update=lock, populate_existing=lock
        )
        if request is None:
            raise NotFound("This request does not exist.")
        return request

    def get_own(self, request_id: uuid.UUID, *, lock: bool = False) -> AccessRequest:
        request = self.get(request_id, lock=lock)
        if request.researcher_id != self._context.caller.account_id:
            raise Forbidden("This request belongs to another Researcher.")
        self._expire_if_due(request)
        return request

    def get_for_owner(self, request_id: uuid.UUID, *, lock: bool = False) -> AccessRequest:
        """Only the owner of the dataset can see or decide its requests (FR-065)."""
        request = self.get(request_id, lock=lock)
        dataset = self._context.services.datasets.get(request.dataset_id)
        if dataset.owner_id != self._context.caller.account_id:
            raise Forbidden("Only the owner of the dataset can decide on this request.")
        return request

    def require_decided(self, request: AccessRequest) -> None:
        """A model that came with the request is decided or withdrawn together with it."""
        self._expire_if_due(request)
        if request.state is RequestState.PENDING:
            raise Conflict(
                "This request is still Pending. Decide on or withdraw the whole request.",
                code="request_pending",
            )

    def open_request(self, researcher_id: uuid.UUID, dataset_id: uuid.UUID) -> AccessRequest | None:
        for request in self._open(
            AccessRequest.researcher_id == researcher_id, AccessRequest.dataset_id == dataset_id
        ):
            self._expire_if_due(request)
            if request.state in OPEN_REQUEST_STATES:
                self._session.flush()
                return request
        self._session.flush()
        return None

    def pending_counts(self, dataset_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, int]:
        rows = self._session.execute(
            select(AccessRequest.dataset_id, func.count())
            .where(AccessRequest.dataset_id.in_(dataset_ids))
            .where(AccessRequest.state == RequestState.PENDING)
            .group_by(AccessRequest.dataset_id)
        )
        return {dataset_id: count for dataset_id, count in rows}

    def counts_by_state(self) -> dict[RequestState, int]:
        rows = self._session.execute(
            select(AccessRequest.state, func.count()).group_by(AccessRequest.state)
        )
        found = {state: count for state, count in rows}
        return {state: found.get(state, 0) for state in RequestState}

    # Views

    def researcher_view(self, request: AccessRequest) -> ResearcherRequestView:
        services = self._context.services
        version = services.datasets.version(request.dataset_version_id)
        dataset = services.datasets.get(request.dataset_id)
        shared = self._shared_fields(request, version)
        chain = shared["chain"]
        return ResearcherRequestView(
            **shared,
            owner_pseudonym=services.accounts.pseudonym(dataset.owner_id),
            license=describe_license(version.license),
            license_accepted_at=request.license_accepted_at,
            label_names=version.label_names,
            can_start_job=request.state is RequestState.APPROVED
            and chain is not None
            and chain.state == ChainState.CONFIRMED
            and services.datasets.is_available(dataset),
        )

    def owner_view(self, request: AccessRequest) -> OwnerRequestView:
        services = self._context.services
        version = services.datasets.version(request.dataset_version_id)
        template = self._session.get(LicenseTemplateVersion, request.accepted_template_version_id)
        assert template is not None
        return OwnerRequestView(
            **self._shared_fields(request, version),
            researcher_pseudonym=services.accounts.pseudonym(request.researcher_id),
            accepted_license=f"{template.name} ({template.code}, version {template.version})",
            license_accepted_at=request.license_accepted_at,
            can_revoke=request.state is RequestState.APPROVED
            and not services.jobs.has_running(request.id),
        )

    def _shared_fields(self, request: AccessRequest, version: DatasetVersion) -> dict:
        return {
            "id": request.id,
            "dataset_id": request.dataset_id,
            "dataset_title": version.title,
            "dataset_version_no": version.version_no,
            "state": request.state,
            "category": request.category,
            "training_mode": request.training_mode,
            "intended_use": request.intended_use,
            "requested_days": request.requested_days,
            "approved_days": request.approved_days,
            "submitted_at": request.submitted_at,
            "decided_at": request.decided_at,
            "expires_at": request.expires_at,
            "decision_reason": request.decision_reason,
            "chain": self._context.services.provenance.decision_state(request.id),
            "models": self._context.services.model_requests.views(request.id),
        }

    # Internals

    @staticmethod
    def _listing(state: RequestState | None):  # noqa: ANN205 - a paginated select
        query = select(AccessRequest).order_by(AccessRequest.submitted_at.desc(), AccessRequest.id)
        return query.where(AccessRequest.state == state) if state else query

    def _open(self, *conditions: object) -> Sequence[AccessRequest]:
        return self._session.scalars(
            select(AccessRequest)
            .where(AccessRequest.state.in_(OPEN_REQUEST_STATES), *conditions)
            .order_by(AccessRequest.submitted_at)
            .with_for_update()
        ).all()

    def _require_pending(self, request: AccessRequest) -> None:
        self._expire_if_due(request)
        if request.state is not RequestState.PENDING:
            raise Conflict(f"This request is already {request.state}.", code="request_not_pending")

    def _title(self, request: AccessRequest) -> str:
        return self._context.services.datasets.version(request.dataset_version_id).title

    def _tell_researcher(self, request: AccessRequest, event: Event, outcome: str) -> None:
        owner_id = self._context.services.datasets.get(request.dataset_id).owner_id
        owner = self._context.services.accounts.pseudonym(owner_id)
        self._context.services.notifications.notify(
            request.researcher_id,
            event,
            f"{owner}, the owner of “{self._title(request)}”, {outcome}.".replace("..", "."),
            related_type="request",
            related_id=request.id,
        )
