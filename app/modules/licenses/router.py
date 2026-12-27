import uuid

from fastapi import APIRouter

from app.core.http import AdminContext, OwnerContext
from app.modules.licenses.schemas import (
    LicenseTemplateCreation,
    LicenseTemplateView,
    LicenseTerms,
)

router = APIRouter(tags=["Licenses"])


@router.get("/licenses", summary="List the license versions an owner can choose")
def offered(context: OwnerContext) -> list[LicenseTemplateView]:
    return [LicenseTemplateView.model_validate(t) for t in context.services.licenses.offered()]


@router.get("/admin/licenses", summary="List every license template version")
def all_versions(context: AdminContext) -> list[LicenseTemplateView]:
    versions = context.services.licenses.all_versions()
    return [LicenseTemplateView.model_validate(item) for item in versions]


@router.post("/admin/licenses", status_code=201, summary="Create a license template")
def create(form: LicenseTemplateCreation, context: AdminContext) -> LicenseTemplateView:
    return LicenseTemplateView.model_validate(context.services.licenses.create(form))


@router.post(
    "/admin/licenses/{code}/versions", status_code=201, summary="Add a new version of a template"
)
def create_version(code: str, terms: LicenseTerms, context: AdminContext) -> LicenseTemplateView:
    return LicenseTemplateView.model_validate(context.services.licenses.create_version(code, terms))


@router.post("/admin/licenses/{template_version_id}/retire", summary="Retire a template version")
def retire(template_version_id: uuid.UUID, context: AdminContext) -> LicenseTemplateView:
    template = context.services.licenses.retire(template_version_id)
    return LicenseTemplateView.model_validate(template)
