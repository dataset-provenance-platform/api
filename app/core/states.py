"""Controlled values and the only transitions allowed between states (SRS 3.7.7)."""

from enum import StrEnum
from typing import Any

from app.core.errors import Conflict


class Role(StrEnum):
    OWNER = "Dataset Owner"
    RESEARCHER = "Researcher"
    ADMIN = "Administrator"


class AccountState(StrEnum):
    ACTIVE = "Active"
    LOCKED = "Locked"
    SUSPENDED = "Suspended"


class NodeState(StrEnum):
    REACHABLE = "Reachable"
    UNREACHABLE = "Unreachable"
    DEACTIVATED = "Deactivated"


class TemplateState(StrEnum):
    ACTIVE = "Active"
    RETIRED = "Retired"


class DatasetState(StrEnum):
    PENDING_CHAIN = "Pending Chain"
    ACTIVE = "Active"
    REGISTRATION_FAILED = "Registration Failed"
    WITHDRAWN = "Withdrawn"


class RequestState(StrEnum):
    PENDING = "Pending"
    APPROVED = "Approved"
    REJECTED = "Rejected"
    WITHDRAWN = "Withdrawn"
    EXPIRED = "Expired"
    CLOSED = "Closed"
    REVOKED = "Revoked"


class JobState(StrEnum):
    QUEUED = "Queued"
    RUNNING = "Running"
    COMPLETED = "Completed"
    FAILED = "Failed"
    CANCELLED = "Cancelled"


class ChainState(StrEnum):
    PENDING = "Pending"
    CONFIRMED = "Confirmed"
    FAILED = "Failed"


class ModelRequestState(StrEnum):
    """An owner's answer to a researcher's own model."""

    PENDING = "Pending"
    APPROVED = "Approved"
    REJECTED = "Rejected"
    # Withdrawn by the researcher, or left open when the access request ended
    CLOSED = "Closed"


class StartingPoint(StrEnum):
    """Where the first values of an own model come from."""

    RANDOM = "Random values"
    UPLOADED = "Weights of the researcher"
    RESULT = "An earlier result"


class TrainingMode(StrEnum):
    C2D = "Compute-to-Data"
    FL = "Federated Learning"


class ResearchCategory(StrEnum):
    UNDERGRADUATE = "Undergraduate project"
    POSTGRADUATE = "Postgraduate thesis"
    STAFF = "Staff research"
    OTHER = "Other academic research"


class Language(StrEnum):
    AMHARIC = "Amharic"
    AFAAN_OROMO = "Afaan Oromo"
    TIGRINYA = "Tigrinya"
    SOMALI = "Somali"
    ENGLISH = "English"
    OTHER = "Other"


class ChainEvent(StrEnum):
    REGISTER_DATASET = "registerDataset"
    RECORD_VERSION = "recordVersion"
    SET_DATASET_STATUS = "setDatasetStatus"
    RECORD_DECISION = "recordDecision"
    RECORD_JOB_EVENT = "recordJobEvent"
    RECORD_MODEL_DECISION = "recordModelDecision"


OPEN_REQUEST_STATES = (RequestState.PENDING, RequestState.APPROVED)
OPEN_JOB_STATES = (JobState.QUEUED, JobState.RUNNING)

# Grouped by type, because several state types share names such as "Active" and "Pending".
_TRANSITIONS: dict[type[StrEnum], dict[Any, set[Any]]] = {
    AccountState: {
        AccountState.ACTIVE: {AccountState.LOCKED, AccountState.SUSPENDED},
        AccountState.LOCKED: {AccountState.ACTIVE, AccountState.SUSPENDED},
        AccountState.SUSPENDED: {AccountState.ACTIVE},
    },
    NodeState: {
        NodeState.REACHABLE: {NodeState.UNREACHABLE, NodeState.DEACTIVATED},
        NodeState.UNREACHABLE: {NodeState.REACHABLE, NodeState.DEACTIVATED},
    },
    TemplateState: {TemplateState.ACTIVE: {TemplateState.RETIRED}},
    DatasetState: {
        DatasetState.PENDING_CHAIN: {DatasetState.ACTIVE, DatasetState.REGISTRATION_FAILED},
        DatasetState.REGISTRATION_FAILED: {DatasetState.PENDING_CHAIN},
        DatasetState.ACTIVE: {DatasetState.WITHDRAWN},
    },
    RequestState: {
        RequestState.PENDING: {
            RequestState.APPROVED,
            RequestState.REJECTED,
            RequestState.WITHDRAWN,
            RequestState.EXPIRED,
            RequestState.CLOSED,
        },
        RequestState.APPROVED: {
            RequestState.EXPIRED,
            RequestState.CLOSED,
            RequestState.REVOKED,
        },
    },
    JobState: {
        JobState.QUEUED: {JobState.RUNNING, JobState.FAILED, JobState.CANCELLED},
        JobState.RUNNING: {JobState.COMPLETED, JobState.FAILED, JobState.CANCELLED},
    },
    ModelRequestState: {
        ModelRequestState.PENDING: {
            ModelRequestState.APPROVED,
            ModelRequestState.REJECTED,
            ModelRequestState.CLOSED,
        },
    },
    ChainState: {
        ChainState.PENDING: {ChainState.CONFIRMED, ChainState.FAILED},
        ChainState.FAILED: {ChainState.PENDING},
    },
}


def move(record: Any, target: StrEnum, *, attribute: str = "state") -> None:
    """Change a record's state, refusing any transition the SRS does not allow."""
    current = getattr(record, attribute)
    if target is current:
        return
    if target not in _TRANSITIONS[type(target)].get(current, set()):
        raise Conflict(
            f"This record is {current} and cannot become {target}.", code="invalid_transition"
        )
    setattr(record, attribute, target)
