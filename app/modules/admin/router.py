import uuid

from fastapi import APIRouter

from app.core.http import AdminContext, UserContext
from app.core.pagination import PageNumber
from app.core.schemas import Page
from app.core.states import AccountState, Role
from app.modules.accounts.schemas import AccountView, AdministratorCreation
from app.modules.admin.schemas import (
    Dashboard,
    PlatformSettings,
    ReasonBody,
    SubjectAreaChange,
    SubjectAreaCreation,
    SubjectAreaView,
    SystemStatus,
)

router = APIRouter(tags=["Administration"])


@router.get("/dashboard", summary="Show counts for the caller's dashboard")
def dashboard(context: UserContext) -> Dashboard:
    return context.services.admin.dashboard()


@router.get("/admin/users", summary="Search accounts")
def users(
    context: AdminContext,
    page: PageNumber = 1,
    search: str | None = None,
    role: Role | None = None,
    state: AccountState | None = None,
) -> Page[AccountView]:
    return context.services.accounts.search(search, role, state, page)


@router.get("/admin/users/{account_id}", summary="Show an account")
def user(account_id: uuid.UUID, context: AdminContext) -> AccountView:
    return AccountView.model_validate(context.services.accounts.get(account_id))


@router.post("/admin/users", status_code=201, summary="Create an Administrator account")
def create_administrator(form: AdministratorCreation, context: AdminContext) -> AccountView:
    return AccountView.model_validate(context.services.accounts.create_administrator(form))


@router.post("/admin/users/{account_id}/suspend", summary="Suspend an account")
def suspend(account_id: uuid.UUID, form: ReasonBody, context: AdminContext) -> AccountView:
    return AccountView.model_validate(context.services.accounts.suspend(account_id, form.reason))


@router.post("/admin/users/{account_id}/reactivate", summary="Reactivate an account")
def reactivate(account_id: uuid.UUID, form: ReasonBody, context: AdminContext) -> AccountView:
    account = context.services.accounts.reactivate(account_id, form.reason)
    return AccountView.model_validate(account)


@router.get("/admin/subject-areas", summary="List every subject area")
def subject_areas(context: AdminContext) -> list[SubjectAreaView]:
    areas = context.services.admin.subject_areas(include_inactive=True)
    return [SubjectAreaView.model_validate(area) for area in areas]


@router.post("/admin/subject-areas", status_code=201, summary="Add a subject area")
def add_subject_area(form: SubjectAreaCreation, context: AdminContext) -> SubjectAreaView:
    return SubjectAreaView.model_validate(context.services.admin.add_subject_area(form))


@router.put("/admin/subject-areas/{code}", summary="Rename, activate or deactivate a subject area")
def change_subject_area(
    code: str, form: SubjectAreaChange, context: AdminContext
) -> SubjectAreaView:
    area = context.services.admin.change_subject_area(code, form)
    return SubjectAreaView.model_validate(area)


@router.get("/admin/settings", summary="Show the platform settings")
def settings(context: AdminContext) -> PlatformSettings:
    return PlatformSettings(max_runtime_minutes=context.services.admin.max_runtime_minutes())


@router.put("/admin/settings", summary="Change the platform settings")
def change_settings(form: PlatformSettings, context: AdminContext) -> PlatformSettings:
    context.services.admin.set_max_runtime_minutes(form.max_runtime_minutes)
    return form


@router.get("/admin/status", summary="Show the state of every component")
def status(context: AdminContext) -> SystemStatus:
    return context.services.admin.status()
