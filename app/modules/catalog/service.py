import uuid

from sqlalchemy import Select, or_, select

from app.core.context import Context
from app.core.errors import Gone
from app.core.pagination import paginate
from app.core.schemas import Page
from app.core.states import AccountState, DatasetState, Language, Role
from app.core.text import like_pattern
from app.modules.accounts.models import UserAccount
from app.modules.admin.models import SubjectArea
from app.modules.catalog.schemas import (
    CatalogDataset,
    CatalogFilters,
    CatalogItem,
    CatalogQuery,
    FilterOption,
    OpenRequest,
    Sort,
)
from app.modules.datasets.models import Dataset, DatasetVersion
from app.modules.licenses.models import DatasetLicense, LicenseTemplateVersion
from app.modules.licenses.service import describe as describe_license

EXCERPT_LENGTH = 200


class CatalogService:
    """Read-only search over Active datasets of owners who are not suspended (3.2.5)."""

    def __init__(self, context: Context) -> None:
        self._context = context
        self._session = context.session

    def search(self, query: CatalogQuery) -> Page[CatalogItem]:
        rows, total = paginate(self._session, self._statement(query), query.page)
        items = [
            CatalogItem(
                id=dataset.id,
                title=version.title,
                excerpt=version.description[:EXCERPT_LENGTH],
                languages=version.languages,
                subject_area=subject,
                example_count=version.example_count,
                license_name=license_name,
                owner_pseudonym=pseudonym,
                version_no=version.version_no,
                registered_at=dataset.created_at,
            )
            for dataset, version, subject, license_name, pseudonym in rows
        ]
        return Page(items=items, page=query.page, total=total)

    def dataset(self, dataset_id: uuid.UUID) -> CatalogDataset:
        services = self._context.services
        dataset = services.datasets.get(dataset_id)
        if not services.datasets.is_available(dataset):
            raise Gone("This dataset is no longer available", code="dataset_unavailable")
        version = services.datasets.current_version(dataset)
        subject = services.admin.subject_area(version.subject_code)
        is_researcher = self._context.caller.role is Role.RESEARCHER
        open_request = self._open_request(dataset.id) if is_researcher else None
        return CatalogDataset(
            id=dataset.id,
            state=dataset.state,
            title=version.title,
            description=version.description,
            languages=version.languages,
            subject_area=subject.name if subject else version.subject_code,
            task_type=version.task_type,
            provenance_notes=version.provenance_notes,
            file_format=version.file_format,
            file_size_bytes=version.file_size_bytes,
            example_count=version.example_count,
            label_names=version.label_names,
            version_no=version.version_no,
            version_note=version.version_note,
            fingerprint=version.fingerprint,
            owner_pseudonym=services.accounts.pseudonym(dataset.owner_id),
            registered_at=dataset.created_at,
            license=describe_license(version.license),
            chain=services.provenance.version_state(version.id),
            can_request=is_researcher and open_request is None,
            open_request=open_request,
        )

    def filters(self) -> CatalogFilters:
        services = self._context.services
        names = {item.code: item.name for item in reversed(services.licenses.all_versions())}
        return CatalogFilters(
            languages=[FilterOption(value=item, label=item) for item in Language],
            subjects=[
                FilterOption(value=item.code, label=item.name)
                for item in services.admin.subject_areas()
            ],
            licenses=[
                FilterOption(value=code, label=f"{code}: {name}")
                for code, name in sorted(names.items())
            ],
        )

    def _open_request(self, dataset_id: uuid.UUID) -> OpenRequest | None:
        request = self._context.services.requests.open_request(
            self._context.caller.account_id, dataset_id
        )
        if request is None:
            return None
        return OpenRequest(
            id=request.id,
            state=request.state,
            reason=f"You already have an open request for this dataset ({request.state}).",
        )

    @staticmethod
    def _statement(query: CatalogQuery) -> Select:
        statement = (
            select(
                Dataset,
                DatasetVersion,
                SubjectArea.name,
                LicenseTemplateVersion.name,
                UserAccount.pseudonym,
            )
            .join(DatasetVersion, DatasetVersion.id == Dataset.current_version_id)
            .join(SubjectArea, SubjectArea.code == DatasetVersion.subject_code)
            .join(DatasetLicense, DatasetLicense.dataset_version_id == DatasetVersion.id)
            .join(
                LicenseTemplateVersion,
                LicenseTemplateVersion.id == DatasetLicense.template_version_id,
            )
            .join(UserAccount, UserAccount.id == Dataset.owner_id)
            .where(Dataset.state == DatasetState.ACTIVE)
            .where(UserAccount.state != AccountState.SUSPENDED)
        )
        if query.keyword and query.keyword.strip():
            pattern = like_pattern(query.keyword)
            statement = statement.where(
                or_(
                    DatasetVersion.title.ilike(pattern),
                    DatasetVersion.description.ilike(pattern),
                )
            )
        if query.language:
            statement = statement.where(DatasetVersion.languages.contains([query.language.value]))
        if query.subject:
            statement = statement.where(DatasetVersion.subject_code == query.subject)
        if query.license:
            statement = statement.where(LicenseTemplateVersion.code == query.license)
        if query.min_examples:
            statement = statement.where(DatasetVersion.example_count >= query.min_examples)
        order = {
            Sort.NEWEST: Dataset.created_at.desc(),
            Sort.TITLE: DatasetVersion.title.asc(),
            Sort.EXAMPLES: DatasetVersion.example_count.desc(),
        }[query.sort]
        return statement.order_by(order, Dataset.id)
