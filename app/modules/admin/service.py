from datetime import timedelta
from typing import Any

from sqlalchemy import func, select

from app.core.context import Context
from app.core.errors import Conflict, NotFound
from app.core.states import NodeState, Role
from app.integrations.chain import ChainUnavailable
from app.integrations.training import TrainingServiceRefused, TrainingServiceUnavailable
from app.modules.accounts.models import UserAccount
from app.modules.admin.models import PlatformSetting, ServiceHealth, SubjectArea
from app.modules.admin.schemas import (
    ComponentStatus,
    Dashboard,
    SubjectAreaChange,
    SubjectAreaCreation,
    SystemStatus,
)
from app.modules.audit.actions import Action
from app.modules.datasets.models import Dataset
from app.modules.jobs.models import TrainingJob
from app.modules.requests.models import AccessRequest

MAX_RUNTIME = "max_runtime_minutes"
COMPONENT_NAMES = {
    "blockchain": "Blockchain node",
    "aggregation": "Aggregation server",
    "evaluator": "Evaluation environment",
    "worker": "Background worker",
}


class AdminService:
    """Reference lists, settings, health checks and the dashboards (3.2.15)."""

    def __init__(self, context: Context) -> None:
        self._context = context
        self._session = context.session

    # Subject areas (FR-115)

    def subject_areas(self, *, include_inactive: bool = False) -> list[SubjectArea]:
        query = select(SubjectArea).order_by(SubjectArea.name)
        if not include_inactive:
            query = query.where(SubjectArea.active)
        return list(self._session.scalars(query))

    def subject_area(self, code: str) -> SubjectArea | None:
        return self._session.get(SubjectArea, code)

    def add_subject_area(self, form: SubjectAreaCreation) -> SubjectArea:
        if self.subject_area(form.code):
            raise self._taken("code", "This code is already used.")
        self._require_free_name(form.name)
        now = self._context.now
        area = SubjectArea(
            code=form.code, name=form.name, active=True, created_at=now, updated_at=now
        )
        self._session.add(area)
        self._session.flush()
        self._context.services.audit.record(Action.SUBJECT_AREA_CHANGE, target=form.code)
        return area

    def change_subject_area(self, code: str, form: SubjectAreaChange) -> SubjectArea:
        area = self.subject_area(code)
        if area is None:
            raise NotFound("This subject area does not exist.")
        if form.name != area.name:
            self._require_free_name(form.name)
        area.name, area.active, area.updated_at = form.name, form.active, self._context.now
        self._context.services.audit.record(
            Action.SUBJECT_AREA_CHANGE, target=code, active=form.active
        )
        return area

    def _require_free_name(self, name: str) -> None:
        if self._session.scalar(select(SubjectArea).where(SubjectArea.name == name)):
            raise self._taken("name", "This name is already used.")

    @staticmethod
    def _taken(field: str, message: str) -> Conflict:
        return Conflict(message, details=[{"field": field, "message": message}])

    # Settings (FR-086, FR-115)

    def max_runtime_minutes(self) -> int:
        stored = self._session.get(PlatformSetting, MAX_RUNTIME)
        return stored.value if stored else self._context.settings.default_max_runtime_minutes

    def set_max_runtime_minutes(self, minutes: int) -> None:
        self._session.merge(
            PlatformSetting(key=MAX_RUNTIME, value=minutes, updated_at=self._context.now)
        )
        self._context.services.audit.record(
            Action.SETTING_CHANGE, target=MAX_RUNTIME, value=minutes
        )

    # Health checks, run by the worker (FR-117)

    def check_components(self) -> None:
        container = self._context.container
        try:
            chain = container.chain.status()
            self._save_health(
                "blockchain",
                True,
                {
                    "chainId": str(chain.chain_id),
                    "latestBlock": str(chain.latest_block),
                    "contractAddress": chain.contract_address,
                },
            )
        except ChainUnavailable as error:
            self._save_health("blockchain", False, {"error": str(error)})
        for name, service in (
            ("aggregation", container.aggregation),
            ("evaluator", container.evaluator),
        ):
            try:
                self._save_health(
                    name, True, {key: str(value) for key, value in service.health().items()}
                )
            except (TrainingServiceUnavailable, TrainingServiceRefused) as error:
                self._save_health(name, False, {"error": str(error)})
        for node in self._context.services.nodes.all():
            self._context.services.nodes.check(node)
        self._save_health("worker", True, {})

    def _save_health(self, component: str, reachable: bool, detail: dict[str, Any]) -> None:
        self._session.merge(
            ServiceHealth(
                component=component,
                reachable=reachable,
                detail=detail,
                checked_at=self._context.now,
            )
        )

    def status(self) -> SystemStatus:
        services, now = self._context.services, self._context.now
        stored = {item.component: item for item in self._session.scalars(select(ServiceHealth))}
        # A result this old means that the worker itself has stopped.
        oldest = now - timedelta(seconds=4 * self._context.settings.health_interval_seconds)
        components = [
            ComponentStatus(
                name="Database", state=NodeState.REACHABLE, last_checked_at=now, details={}
            )
        ]
        for key, name in COMPONENT_NAMES.items():
            health = stored.get(key)
            fresh = health is not None and health.checked_at >= oldest
            details = dict(health.detail) if health else {}
            if not fresh:
                details = {"error": "No recent health check"}
            reachable = health is not None and fresh and health.reachable
            components.append(
                ComponentStatus(
                    name=name,
                    state=NodeState.REACHABLE if reachable else NodeState.UNREACHABLE,
                    last_checked_at=health.checked_at if health else None,
                    details=details,
                )
            )
        nodes = [
            ComponentStatus(
                name=node.name,
                state=node.state,
                last_checked_at=node.last_checked_at,
                details={"error": node.last_error} if node.last_error else {},
            )
            for node in services.nodes.all()
        ]
        return SystemStatus(
            components=components, nodes=nodes, transactions=services.provenance.counts()
        )

    # Dashboards

    def dashboard(self) -> Dashboard:
        services, caller = self._context.services, self._context.caller
        board = Dashboard(unread_notifications=services.notifications.unread())
        if caller.role is Role.OWNER:
            mine = Dataset.owner_id == caller.account_id
            board.datasets = self._count(Dataset.state, mine)
            board.requests = self._count(
                AccessRequest.state,
                AccessRequest.dataset_id.in_(select(Dataset.id).where(mine)),
            )
        elif caller.role is Role.RESEARCHER:
            board.requests = self._count(
                AccessRequest.state, AccessRequest.researcher_id == caller.account_id
            )
            board.jobs = self._count(
                TrainingJob.state, TrainingJob.researcher_id == caller.account_id
            )
        else:
            board.users = self._count(UserAccount.role)
            board.datasets = self._count(Dataset.state)
            board.requests = self._count(AccessRequest.state)
            board.jobs = self._count(TrainingJob.state)
            board.transactions = services.provenance.counts()
        return board

    def _count(self, column: Any, *conditions: Any) -> dict[Any, int]:
        rows = self._session.execute(
            select(column, func.count()).where(*conditions).group_by(column)
        )
        return {value: count for value, count in rows}
