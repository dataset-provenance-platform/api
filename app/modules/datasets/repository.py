import uuid
from collections.abc import Sequence

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.modules.datasets.models import Dataset, DatasetVersion
from app.modules.licenses.models import DatasetLicense


class DatasetRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def get(self, dataset_id: uuid.UUID, *, lock: bool = False) -> Dataset | None:
        return self._session.get(Dataset, dataset_id, with_for_update=lock, populate_existing=lock)

    def version(self, version_id: uuid.UUID | None) -> DatasetVersion | None:
        return self._session.get(DatasetVersion, version_id) if version_id else None

    def versions(self, dataset_id: uuid.UUID) -> Sequence[DatasetVersion]:
        return self._session.scalars(
            select(DatasetVersion)
            .where(DatasetVersion.dataset_id == dataset_id)
            .order_by(DatasetVersion.version_no.desc())
        ).all()

    def owned_by(self, owner_id: uuid.UUID):  # noqa: ANN201 - a paginated select
        return (
            select(Dataset, DatasetVersion)
            .join(DatasetVersion, DatasetVersion.id == Dataset.current_version_id)
            .where(Dataset.owner_id == owner_id)
            .order_by(Dataset.updated_at.desc(), Dataset.id)
        )

    def delete_version(self, version: DatasetVersion) -> None:
        self._session.execute(
            delete(DatasetLicense).where(DatasetLicense.dataset_version_id == version.id)
        )
        self._session.execute(delete(DatasetVersion).where(DatasetVersion.id == version.id))
        self._session.expunge(version)

    def delete(self, dataset: Dataset, version: DatasetVersion) -> None:
        dataset.current_version_id = None
        self._session.flush()
        self.delete_version(version)
        self._session.delete(dataset)
        self._session.flush()
