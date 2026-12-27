import uuid
from dataclasses import dataclass

from sqlalchemy import Select, func, select

from app.core.context import Context
from app.core.errors import Conflict
from app.core.states import DatasetState
from app.modules.audit.actions import Action
from app.modules.datasets.models import Dataset, DatasetVersion
from app.modules.notifications.events import Event

_REGISTRATION_LOCK = 7_301_001


@dataclass(frozen=True)
class Candidate:
    """The values of a new registration or edit that must not exist elsewhere."""

    fingerprint: str
    duplicate_key: str
    file_hash: str | None
    # Set for an edit, which is not compared with its own dataset.
    dataset_id: uuid.UUID | None = None


@dataclass(frozen=True)
class Match:
    kind: str
    dataset_id: uuid.UUID
    owner_id: uuid.UUID
    title: str
    version_no: int


class DuplicateService:
    """Blocks a dataset that is already registered (3.2.4)."""

    def __init__(self, context: Context) -> None:
        self._context = context
        self._session = context.session

    def check(self, candidate: Candidate, owner_id: uuid.UUID) -> None:
        """Refuse a duplicate. The lock makes simultaneous submissions wait for each other."""
        self._session.execute(select(func.pg_advisory_xact_lock(_REGISTRATION_LOCK)))
        match = self.find(candidate)
        if match:
            self.refuse(match, owner_id)

    def find(self, candidate: Candidate) -> Match | None:
        checks = [
            ("fingerprint", DatasetVersion.fingerprint == candidate.fingerprint),
            ("duplicate key", DatasetVersion.duplicate_key == candidate.duplicate_key),
        ]
        if candidate.file_hash:
            checks.append(("file hash", DatasetVersion.file_hash == candidate.file_hash))
        for kind, condition in checks:
            row = self._session.execute(
                self._registered(candidate.dataset_id).where(condition)
            ).first()
            if row:
                return Match(kind, *row)
        return None

    def refuse(self, match: Match, owner_id: uuid.UUID) -> None:
        """Record the attempt, tell the owner and raise the refusal (FR-033, FR-035)."""
        message = self.message(match, owner_id)
        pseudonym = self._context.services.accounts.pseudonym(owner_id)
        with self._context.separate() as separate:
            separate.services.audit.record(
                Action.DUPLICATE_BLOCKED,
                outcome="Refused",
                actor_pseudonym=pseudonym,
                target=str(match.dataset_id),
                matchType=match.kind,
            )
            separate.services.notifications.notify(
                owner_id, Event.DUPLICATE_BLOCKED, f"Your submission was blocked. {message}"
            )
        raise Conflict(message, code="duplicate_dataset")

    @staticmethod
    def message(match: Match | None, owner_id: uuid.UUID) -> str:
        """Name the match only when it belongs to the same owner."""
        if match and match.owner_id == owner_id:
            return (
                f"You already registered this dataset: “{match.title}”, version {match.version_no}."
            )
        return "An identical dataset is already registered."

    def _registered(self, except_dataset: uuid.UUID | None) -> Select:
        query = (
            select(Dataset.id, Dataset.owner_id, DatasetVersion.title, DatasetVersion.version_no)
            .join(Dataset, Dataset.id == DatasetVersion.dataset_id)
            .where(Dataset.state != DatasetState.REGISTRATION_FAILED)
            .order_by(DatasetVersion.created_at)
        )
        return query.where(Dataset.id != except_dataset) if except_dataset else query
