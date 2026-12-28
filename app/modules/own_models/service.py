import binascii
import secrets
import uuid
from base64 import b64decode, b64encode
from typing import Any

from cryptography.exceptions import InvalidTag
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.core.context import Context
from app.core.errors import AppError, Conflict, Forbidden, Invalid, NotFound, field_error
from app.core.schemas import ErrorDetail
from app.core.sealing import seal
from app.core.states import StartingPoint
from app.modules.audit.actions import Action
from app.modules.jobs.templates import OWN_DESIGN
from app.modules.own_models import package as packages
from app.modules.own_models.design import MAX_NUMBERS, MAX_VALUES, ModelDesign, follow
from app.modules.own_models.models import OwnModel
from app.modules.own_models.package import BadPackage, Package
from app.modules.own_models.pytorch_code import write_code
from app.modules.own_models.schemas import (
    DesignCheck,
    LayerView,
    ModelCreation,
    ModelFacts,
    ModelFromResult,
    ModelReference,
    ModelView,
)

MAX_MODELS = 50


class OwnModelService:
    """Models that researchers design (OM-01 to OM-07, OM-18, OM-19).

    A model is written once. A change makes a new model with a new fingerprint, because owners
    approve one exact model and not a name.
    """

    def __init__(self, context: Context) -> None:
        self._context = context
        self._session = context.session
        self._box = context.container.model_box

    # Designing

    def check(self, design: ModelDesign) -> DesignCheck:
        stages, problems = follow(design)
        return DesignCheck(
            layers=[
                LayerView(
                    index=int(stage.name.rpartition("_")[2]) - 1,
                    name=stage.name,
                    positions=stage.length,
                    size=stage.size,
                    learned_numbers=stage.numbers,
                )
                for stage in stages
            ],
            learned_numbers=sum(stage.numbers for stage in stages),
            max_learned_numbers=MAX_NUMBERS,
            intermediate_values=sum(stage.values for stage in stages),
            max_intermediate_values=MAX_VALUES,
            problems=[
                ErrorDetail(field=f"design.{item.place}", message=item.message) for item in problems
            ],
        )

    def code(self, design: ModelDesign) -> str:
        self._require_valid(design)
        return write_code(OWN_DESIGN, design)

    def _require_valid(self, design: ModelDesign) -> DesignCheck:
        check = self.check(design)
        if check.problems:
            raise Invalid(
                "This design cannot be trained yet.",
                code="design_not_valid",
                details=[item.model_dump(by_alias=True) for item in check.problems],
            )
        return check

    # Saving

    def create(self, form: ModelCreation) -> OwnModel:
        self._require_valid(form.design)
        if form.starting_weights is None:
            package = Package(form.design, _new_salt())
            return self._save(form.name, form.purpose, package, StartingPoint.RANDOM)
        try:
            content = b64decode(form.starting_weights, validate=True)
            weights, labels = packages.read_weights(content, form.design)
        except binascii.Error as error:
            raise field_error("startingWeights", "The file was not sent correctly.") from error
        except BadPackage as error:
            raise field_error("startingWeights", str(error)) from error
        package = Package(form.design, _new_salt(), weights, labels)
        return self._save(form.name, form.purpose, package, StartingPoint.UPLOADED)

    def create_from_result(self, form: ModelFromResult) -> OwnModel:
        """A new model that goes on from the trained weights of a result (OM-18)."""
        job = self._context.services.jobs.get_own(form.job_id)
        if job.own_model_id is None:
            raise Conflict(
                "Only results of your own models can be trained further.",
                code="not_an_own_model",
            )
        design, weights, labels = packages.read_result(
            self._context.services.results.read_model(job)
        )
        package = Package(design, _new_salt(), weights, labels)
        return self._save(form.name, form.purpose, package, StartingPoint.RESULT)

    def _save(self, name: str, purpose: str, package: Package, start: StartingPoint) -> OwnModel:
        caller, check = self._context.caller, self.check(package.design)
        mine = select(func.count()).where(
            OwnModel.researcher_id == caller.account_id, OwnModel.deleted_at.is_(None)
        )
        if (self._session.scalar(mine) or 0) >= MAX_MODELS:
            raise Conflict(
                f"You have {MAX_MODELS} models. Delete one that you do not need any more.",
                code="too_many_models",
            )
        content, model_id = packages.write(package), uuid.uuid4()
        model = OwnModel(
            id=model_id,
            researcher_id=caller.account_id,
            name=name,
            purpose=purpose,
            fingerprint=packages.fingerprint(content),
            layer_count=len(package.design.layers),
            learned_numbers=check.learned_numbers,
            starts_from=start,
            package=self._box.seal(content, str(model_id)),
            created_at=self._context.now,
        )
        try:
            with self._session.begin_nested():
                self._session.add(model)
        except IntegrityError as error:
            raise field_error(
                "name", "You already have a model with this name.", code="name_taken"
            ) from error
        self._context.services.audit.record(
            Action.OWN_MODEL_CREATE, target=str(model.id), fingerprint=model.fingerprint
        )
        return model

    def delete(self, model_id: uuid.UUID) -> None:
        """Erase the design and the weights. The fingerprint stays in the history (OM-19)."""
        model = self.get_own(model_id, lock=True)
        reason = self.kept_because(model)
        if reason:
            raise Conflict(reason, code="model_in_use")
        model.package, model.deleted_at = None, self._context.now
        self._session.flush()
        self._context.services.audit.record(
            Action.OWN_MODEL_DELETE, target=str(model.id), fingerprint=model.fingerprint
        )

    def kept_because(self, model: OwnModel) -> str | None:
        services = self._context.services
        if services.jobs.has_open_for_model(model.id):
            return "A training job uses this model. Wait until it ends, or cancel it."
        if services.model_requests.is_waiting(model.id):
            return "A data owner is deciding about this model. Withdraw the question first."
        if services.evaluation.is_waiting_for_model(model.id):
            return "An evaluation uses this model. Wait until it ends."
        return None

    # Reading

    def mine(self) -> list[ModelFacts]:
        models = self._session.scalars(
            select(OwnModel)
            .where(OwnModel.researcher_id == self._context.caller.account_id)
            .where(OwnModel.deleted_at.is_(None))
            .order_by(OwnModel.created_at.desc(), OwnModel.id)
        )
        return [self.facts(model) for model in models]

    def get(self, model_id: uuid.UUID, *, lock: bool = False) -> OwnModel:
        model = self._session.get(OwnModel, model_id, with_for_update=lock)
        if model is None:
            raise NotFound("This model does not exist.")
        return model

    def get_own(self, model_id: uuid.UUID, *, lock: bool = False) -> OwnModel:
        """Nobody else can open a model, not even an Administrator (OM-07)."""
        model = self.get(model_id, lock=lock)
        if model.researcher_id != self._context.caller.account_id:
            raise Forbidden("This model belongs to another Researcher.")
        if model.deleted_at:
            raise NotFound("You deleted this model.")
        return model

    def view(self, model_id: uuid.UUID) -> ModelView:
        model = self.get_own(model_id)
        package = packages.read(self._content(model))
        return ModelView(
            **self.facts(model).model_dump(),
            design=package.design,
            check=self.check(package.design),
            label_names=package.label_names,
            uses=self._context.services.model_requests.uses(model.id),
            kept_because=self.kept_because(model),
        )

    def design(self, model_id: uuid.UUID) -> ModelDesign:
        return packages.read(self._content(self.get_own(model_id))).design

    @staticmethod
    def facts(model: OwnModel) -> ModelFacts:
        return ModelFacts.model_validate(model)

    def reference(self, model_id: uuid.UUID | None) -> ModelReference | None:
        if model_id is None:
            return None
        model = self.get(model_id)
        return ModelReference(
            id=model.id,
            name=model.name,
            fingerprint=model.fingerprint,
            is_deleted=model.deleted_at is not None,
        )

    def _content(self, model: OwnModel) -> bytes:
        if model.package is None:
            raise Conflict("The researcher deleted this model.", code="model_deleted")
        try:
            return self._box.open(model.package, str(model.id))
        except InvalidTag as error:
            raise AppError("This model cannot be decrypted.", code="model_unreadable") from error

    # Training

    def order(self, model_id: uuid.UUID, service_key: str, purpose: str) -> dict[str, Any]:
        """The part of an order that only the service with this key can read (OM-14)."""
        model = self.get(model_id)
        sealed = seal(service_key, self._content(model), purpose)
        return {
            "reference": model.fingerprint,
            "package": b64encode(sealed).decode(),
            "resultKey": self._box.results.public,
        }

    def open_result(self, model_id: uuid.UUID, sealed: bytes, job_id: uuid.UUID) -> bytes:
        """Decrypt a trained model and check that it has the approved design (OM-15)."""
        content = self._box.results.open(sealed, str(job_id))
        approved = packages.read(self._content(self.get(model_id))).design
        design, weights, labels = packages.read_result(content)
        if design != approved or not weights or not labels:
            raise BadPackage("The result does not belong to the approved model.")
        return content


def _new_salt() -> str:
    return secrets.token_hex(16)
