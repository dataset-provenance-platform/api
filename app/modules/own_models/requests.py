import uuid
from collections.abc import Sequence

from sqlalchemy import Select, select

from app.core.context import Context
from app.core.errors import Conflict, NotFound, field_error
from app.core.states import ChainState, ModelRequestState, RequestState, move
from app.modules.notifications.events import Event
from app.modules.own_models.models import ModelRequest, OwnModel
from app.modules.own_models.schemas import ModelUse, RequestModelView
from app.modules.requests.models import AccessRequest


class ModelRequestService:
    """Which own model may be trained under which access request (OM-08 to OM-12).

    An owner always decides about one exact model, on top of the access to the dataset.
    """

    def __init__(self, context: Context) -> None:
        self._context = context
        self._session = context.session

    # Researcher operations

    def attach(self, request: AccessRequest, model_id: uuid.UUID) -> None:
        """Name a model in a new access request. The owner then decides on both together."""
        self._add(request, self._own_model(model_id))

    def ask(self, request: AccessRequest, model_id: uuid.UUID) -> None:
        """Ask to train another model under an access that was already approved (OM-10)."""
        if request.state is not RequestState.APPROVED:
            raise Conflict(
                f"This request is {request.state}. You can ask for another model only while your "
                "access is approved.",
                code="request_not_approved",
            )
        model = self._own_model(model_id)
        for item in self._of_request(request.id):
            if item.state is ModelRequestState.PENDING:
                raise Conflict(
                    "The owner has not decided about your last question yet.", code="model_pending"
                )
            if item.state is ModelRequestState.APPROVED and item.own_model_id == model.id:
                raise Conflict("You can already use this model here.", code="model_approved")
        self._add(request, model)
        self._tell_owner(request, f"asks to train another model, “{model.name}”, on")

    def withdraw(self, request: AccessRequest, model_id: uuid.UUID) -> None:
        item = self._pending(request.id, model_id)
        move(item, ModelRequestState.CLOSED)
        name = self._context.services.own_models.get(model_id).name
        self._tell_owner(request, f"no longer asks to train the model “{name}” on")

    def _add(self, request: AccessRequest, model: OwnModel) -> None:
        self._session.add(
            ModelRequest(
                id=uuid.uuid4(),
                access_request_id=request.id,
                own_model_id=model.id,
                state=ModelRequestState.PENDING,
                asked_at=self._context.now,
            )
        )
        self._session.flush()

    def _own_model(self, model_id: uuid.UUID) -> OwnModel:
        return self._context.services.own_models.get_own(model_id, lock=True)

    # Owner operations

    def decide(
        self, request: AccessRequest, model_id: uuid.UUID, approve: bool, reason: str | None
    ) -> None:
        """Allow or refuse one model, and record the decision on the blockchain (OM-11)."""
        if approve and request.state is not RequestState.APPROVED:
            raise Conflict(f"This request is {request.state}.", code="request_not_approved")
        item = self._pending(request.id, model_id)
        model = self._context.services.own_models.get(model_id)
        if not approve and not reason:
            raise field_error("reason", "Give a reason of 20 to 500 characters.")
        move(item, ModelRequestState.APPROVED if approve else ModelRequestState.REJECTED)
        item.reason, item.decided_at = None if approve else reason, self._context.now
        self._session.flush()
        self._context.services.provenance.record_model_decision(
            request, model.fingerprint, item.state
        )
        self._tell_researcher(request, model, item)

    def waiting(self, request_id: uuid.UUID) -> ModelRequest | None:
        return self._session.scalar(
            select(ModelRequest).where(
                ModelRequest.access_request_id == request_id,
                ModelRequest.state == ModelRequestState.PENDING,
            )
        )

    @staticmethod
    def undecided() -> Select[tuple[uuid.UUID]]:
        """The access requests with a model that waits for the owner's decision."""
        return select(ModelRequest.access_request_id).where(
            ModelRequest.state == ModelRequestState.PENDING
        )

    # Rules started by other features

    def close_open(self, request_id: uuid.UUID) -> None:
        """An open question ends together with its access request."""
        item = self.waiting(request_id)
        if item:
            move(item, ModelRequestState.CLOSED)

    def is_waiting(self, model_id: uuid.UUID) -> bool:
        query = select(ModelRequest.id).where(
            ModelRequest.own_model_id == model_id, ModelRequest.state == ModelRequestState.PENDING
        )
        return self._session.scalar(query.limit(1)) is not None

    def problem_with(self, request: AccessRequest, model: OwnModel) -> str | None:
        """Why this model cannot be trained under this request now, or None (OM-12)."""
        approved = select(ModelRequest.id).where(
            ModelRequest.access_request_id == request.id,
            ModelRequest.own_model_id == model.id,
            ModelRequest.state == ModelRequestState.APPROVED,
        )
        if self._session.scalar(approved) is None:
            return "the owner has not allowed this model"
        chain = self._context.services.provenance.model_state(request.id, model.fingerprint)
        if chain is None or chain.state != ChainState.CONFIRMED:
            return "the permission for this model is not confirmed on the blockchain yet"
        return None

    # Views

    def views(self, request_id: uuid.UUID) -> list[RequestModelView]:
        services = self._context.services
        views = []
        for item in self._of_request(request_id):
            model = services.own_models.get(item.own_model_id)
            views.append(
                RequestModelView(
                    model=services.own_models.facts(model),
                    state=item.state,
                    reason=item.reason,
                    asked_at=item.asked_at,
                    decided_at=item.decided_at,
                    chain=services.provenance.model_state(request_id, model.fingerprint)
                    if item.decided_at
                    else None,
                )
            )
        return views

    def uses(self, model_id: uuid.UUID) -> list[ModelUse]:
        services = self._context.services
        rows = self._session.execute(
            select(ModelRequest, AccessRequest, OwnModel.fingerprint)
            .join(AccessRequest, AccessRequest.id == ModelRequest.access_request_id)
            .join(OwnModel, OwnModel.id == ModelRequest.own_model_id)
            .where(ModelRequest.own_model_id == model_id)
            .order_by(ModelRequest.asked_at.desc(), ModelRequest.id)
        )
        return [
            ModelUse(
                request_id=request.id,
                dataset_title=services.datasets.version(request.dataset_version_id).title,
                request_state=request.state,
                state=item.state,
                reason=item.reason,
                asked_at=item.asked_at,
                decided_at=item.decided_at,
                chain=services.provenance.model_state(request.id, fingerprint)
                if item.decided_at
                else None,
            )
            for item, request, fingerprint in rows
        ]

    # Internals

    def _of_request(self, request_id: uuid.UUID) -> Sequence[ModelRequest]:
        return self._session.scalars(
            select(ModelRequest)
            .where(ModelRequest.access_request_id == request_id)
            .order_by(ModelRequest.asked_at.desc(), ModelRequest.id)
        ).all()

    def _pending(self, request_id: uuid.UUID, model_id: uuid.UUID) -> ModelRequest:
        item = self.waiting(request_id)
        if item is None or item.own_model_id != model_id:
            raise NotFound("There is no open question about this model.")
        return item

    def _tell_owner(self, request: AccessRequest, what: str) -> None:
        services = self._context.services
        owner_id = services.datasets.get(request.dataset_id).owner_id
        title = services.datasets.version(request.dataset_version_id).title
        researcher = services.accounts.pseudonym(request.researcher_id)
        services.notifications.notify(
            owner_id,
            Event.MODEL_RECEIVED,
            f"{researcher} {what} “{title}”.",
            related_type="request",
            related_id=request.id,
        )

    def _tell_researcher(self, request: AccessRequest, model: OwnModel, item: ModelRequest) -> None:
        services = self._context.services
        title = services.datasets.version(request.dataset_version_id).title
        outcome = "did not allow" if item.reason else "allowed"
        reason = f" Reason: {item.reason}" if item.reason else ""
        services.notifications.notify(
            request.researcher_id,
            Event.MODEL_DECIDED,
            f"The owner {outcome} your model “{model.name}” on “{title}”.{reason}",
            related_type="request",
            related_id=request.id,
        )
