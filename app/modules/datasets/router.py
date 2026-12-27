import uuid

from fastapi import APIRouter

from app.core.http import OwnerContext, OwnerOrAdminContext
from app.core.pagination import PageNumber
from app.core.schemas import Page
from app.modules.admin.schemas import SubjectAreaView
from app.modules.datasets.models import Dataset, DatasetVersion
from app.modules.datasets.schemas import (
    DatasetEdit,
    DatasetRegistration,
    DatasetSaved,
    DatasetWithdrawal,
    OwnDatasetSummary,
    OwnDatasetView,
)

router = APIRouter(prefix="/datasets", tags=["Datasets"])


def _saved(dataset: Dataset, version: DatasetVersion) -> DatasetSaved:
    return DatasetSaved(
        id=dataset.id,
        version_no=version.version_no,
        state=version.state,
        fingerprint=version.fingerprint,
    )


@router.get("", summary="List the caller's datasets")
def own_datasets(context: OwnerContext, page: PageNumber = 1) -> Page[OwnDatasetSummary]:
    return context.services.datasets.own_page(page)


@router.get("/subject-areas", summary="List the subject areas an owner can choose")
def subject_areas(context: OwnerContext) -> list[SubjectAreaView]:
    return [SubjectAreaView.model_validate(a) for a in context.services.admin.subject_areas()]


@router.post("", status_code=202, summary="Register a dataset")
def register(form: DatasetRegistration, context: OwnerContext) -> DatasetSaved:
    """The dataset stays Pending Chain until its registration is confirmed on the blockchain."""
    return _saved(*context.services.datasets.register(form))


@router.get("/{dataset_id}", summary="Show an own dataset with all its versions")
def own_dataset(dataset_id: uuid.UUID, context: OwnerOrAdminContext) -> OwnDatasetView:
    return context.services.datasets.own_view(dataset_id)


@router.post("/{dataset_id}/versions", status_code=202, summary="Save an edit as a new version")
def edit(dataset_id: uuid.UUID, form: DatasetEdit, context: OwnerContext) -> DatasetSaved:
    return _saved(*context.services.datasets.edit(dataset_id, form))


@router.post("/{dataset_id}/withdraw", summary="Withdraw a dataset from the catalog")
def withdraw(
    dataset_id: uuid.UUID, form: DatasetWithdrawal, context: OwnerContext
) -> OwnDatasetView:
    context.services.datasets.withdraw(dataset_id, form.reason)
    context.session.flush()
    return context.services.datasets.own_view(dataset_id)
