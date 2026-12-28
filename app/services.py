"""Gives each unit of work one instance of every feature service.

Features reach each other only through this class, never through another feature's tables.
"""

from functools import cached_property

from app.core.context import Context
from app.modules.accounts.service import AccountService
from app.modules.admin.service import AdminService
from app.modules.audit.service import AuditService
from app.modules.catalog.service import CatalogService
from app.modules.datasets.service import DatasetService
from app.modules.duplicates.service import DuplicateService
from app.modules.evaluation.service import EvaluationService
from app.modules.identity.service import IdentityService
from app.modules.jobs.dispatch import JobRunner
from app.modules.jobs.service import JobService
from app.modules.licenses.service import LicenseService
from app.modules.nodes.service import NodeService
from app.modules.notifications.service import NotificationService
from app.modules.own_models.requests import ModelRequestService
from app.modules.own_models.service import OwnModelService
from app.modules.provenance.outbox import Outbox
from app.modules.provenance.service import ProvenanceService
from app.modules.requests.service import RequestService
from app.modules.results.service import ResultService


class Services:
    def __init__(self, context: Context) -> None:
        self._context = context

    @cached_property
    def accounts(self) -> AccountService:
        return AccountService(self._context)

    @cached_property
    def admin(self) -> AdminService:
        return AdminService(self._context)

    @cached_property
    def audit(self) -> AuditService:
        return AuditService(self._context)

    @cached_property
    def catalog(self) -> CatalogService:
        return CatalogService(self._context)

    @cached_property
    def datasets(self) -> DatasetService:
        return DatasetService(self._context)

    @cached_property
    def duplicates(self) -> DuplicateService:
        return DuplicateService(self._context)

    @cached_property
    def evaluation(self) -> EvaluationService:
        return EvaluationService(self._context)

    @cached_property
    def identity(self) -> IdentityService:
        return IdentityService(self._context)

    @cached_property
    def job_runner(self) -> JobRunner:
        return JobRunner(self._context)

    @cached_property
    def jobs(self) -> JobService:
        return JobService(self._context)

    @cached_property
    def licenses(self) -> LicenseService:
        return LicenseService(self._context)

    @cached_property
    def model_requests(self) -> ModelRequestService:
        return ModelRequestService(self._context)

    @cached_property
    def nodes(self) -> NodeService:
        return NodeService(self._context)

    @cached_property
    def notifications(self) -> NotificationService:
        return NotificationService(self._context)

    @cached_property
    def outbox(self) -> Outbox:
        return Outbox(self._context)

    @cached_property
    def own_models(self) -> OwnModelService:
        return OwnModelService(self._context)

    @cached_property
    def provenance(self) -> ProvenanceService:
        return ProvenanceService(self._context)

    @cached_property
    def requests(self) -> RequestService:
        return RequestService(self._context)

    @cached_property
    def results(self) -> ResultService:
        return ResultService(self._context)
