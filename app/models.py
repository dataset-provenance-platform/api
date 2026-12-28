"""Imports every table, so migrations and relationships see the whole schema."""

from app.modules.accounts.models import UserAccount, UserSession
from app.modules.admin.models import PlatformSetting, ServiceHealth, SubjectArea
from app.modules.audit.models import AuditLogEntry
from app.modules.datasets.models import Dataset, DatasetVersion
from app.modules.evaluation.models import BaselineEvaluation
from app.modules.jobs.models import (
    TrainingJob,
    TrainingJobRequest,
    TrainingMetric,
    TrainingTemplate,
)
from app.modules.licenses.models import DatasetLicense, LicenseTemplateVersion
from app.modules.nodes.models import OwnerNode
from app.modules.notifications.models import Notification
from app.modules.own_models.models import ModelRequest, OwnModel
from app.modules.provenance.models import BlockchainRecord
from app.modules.requests.models import AccessRequest

__all__ = [
    "AccessRequest",
    "AuditLogEntry",
    "BaselineEvaluation",
    "BlockchainRecord",
    "Dataset",
    "DatasetLicense",
    "DatasetVersion",
    "LicenseTemplateVersion",
    "ModelRequest",
    "Notification",
    "OwnModel",
    "OwnerNode",
    "PlatformSetting",
    "ServiceHealth",
    "SubjectArea",
    "TrainingJob",
    "TrainingJobRequest",
    "TrainingMetric",
    "TrainingTemplate",
    "UserAccount",
    "UserSession",
]
