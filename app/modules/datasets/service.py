import uuid

from app.core.context import Context
from app.core.errors import Conflict, Forbidden, Gone, NotFound, field_error
from app.core.pagination import paginate
from app.core.schemas import Page
from app.core.states import DatasetState, Role, move
from app.integrations.chain import ChainUnavailable
from app.modules.datasets.fingerprint import duplicate_key, fingerprint
from app.modules.datasets.models import Dataset, DatasetVersion
from app.modules.datasets.repository import DatasetRepository
from app.modules.datasets.schemas import (
    DatasetEdit,
    DatasetForm,
    DatasetRegistration,
    OwnDatasetSummary,
    OwnDatasetView,
    OwnVersionView,
)
from app.modules.duplicates.service import Candidate
from app.modules.licenses.service import describe as describe_license
from app.modules.nodes.models import OwnerNode
from app.modules.notifications.events import Event


class DatasetService:
    """Registration, versions and withdrawal of datasets (3.2.3).

    The dataset file never passes through here: only its facts are read from the node (FR-029).
    """

    def __init__(self, context: Context) -> None:
        self._context = context
        self._datasets = DatasetRepository(context.session)

    # Owner operations

    def register(self, form: DatasetRegistration) -> tuple[Dataset, DatasetVersion]:
        """Save version 1 as Pending Chain and queue its registration (FR-023)."""
        services, now = self._context.services, self._context.now
        owner_id = self._context.caller.account_id
        node = services.nodes.get_own(form.node_id)
        dataset = Dataset(
            id=uuid.uuid4(),
            owner_id=owner_id,
            node_id=node.id,
            state=DatasetState.PENDING_CHAIN,
            created_at=now,
            updated_at=now,
        )
        version = self._build_version(form, node, dataset.id, 1, None)
        self._refuse_duplicate(version, owner_id)
        self._context.session.add(dataset)
        self._context.session.flush()
        self._save_version(version)
        dataset.current_version_id = version.id
        services.provenance.record_registration(version, self._context.caller.pseudonym)
        return dataset, version

    def edit(self, dataset_id: uuid.UUID, form: DatasetEdit) -> tuple[Dataset, DatasetVersion]:
        """Save a new version; it becomes current once it is confirmed on-chain (FR-025)."""
        services = self._context.services
        dataset = self.get_own(dataset_id, lock=True)
        if dataset.state is not DatasetState.ACTIVE:
            raise Conflict(f"This dataset is {dataset.state} and cannot be edited.")
        latest = self._datasets.versions(dataset.id)[0]
        if latest.state is not DatasetState.ACTIVE:
            raise Conflict(
                f"Version {latest.version_no} is not recorded on the blockchain yet. Wait until "
                "it is confirmed before you edit again.",
                code="version_pending",
            )
        node = services.nodes.get(dataset.node_id)
        version = self._build_version(
            form, node, dataset.id, latest.version_no + 1, form.version_note, latest
        )
        self._refuse_duplicate(version, dataset.owner_id, dataset.id)
        self._save_version(version)
        dataset.updated_at = self._context.now
        services.provenance.record_version(version)
        return dataset, version

    def withdraw(self, dataset_id: uuid.UUID, reason: str | None) -> Dataset:
        """Withdraw a dataset and close its open requests. Running jobs finish (FR-027)."""
        services = self._context.services
        dataset = self.get_own(dataset_id, lock=True)
        if dataset.state is not DatasetState.ACTIVE:
            raise Conflict(f"This dataset is {dataset.state} and cannot be withdrawn.")
        latest = self._datasets.versions(dataset.id)[0]
        if latest.state is DatasetState.PENDING_CHAIN:
            raise Conflict("Wait until the new version is recorded on the blockchain.")
        move(dataset, DatasetState.WITHDRAWN)
        dataset.withdrawal_reason, dataset.updated_at = reason or None, self._context.now
        services.requests.close_all_for(dataset.id, self.current_version(dataset).title)
        services.provenance.record_withdrawal(self.current_version(dataset))
        return dataset

    def own_page(self, page: int) -> Page[OwnDatasetSummary]:
        query = self._datasets.owned_by(self._context.caller.account_id)
        rows, total = paginate(self._context.session, query, page)
        pending = self._context.services.requests.pending_counts([row[0].id for row in rows])
        items = [
            OwnDatasetSummary(
                id=dataset.id,
                title=version.title,
                version_no=version.version_no,
                state=dataset.state,
                pending_requests=pending.get(dataset.id, 0),
                updated_at=dataset.updated_at,
            )
            for dataset, version in rows
        ]
        return Page(items=items, page=page, total=total)

    def own_view(self, dataset_id: uuid.UUID) -> OwnDatasetView:
        """The full record, including the declared owner name (FR-013)."""
        services = self._context.services
        dataset = self.get(dataset_id)
        if self._context.caller.role is not Role.ADMIN:
            self._require_owner(dataset)
        versions = self._datasets.versions(dataset.id)
        node = services.nodes.get(dataset.node_id)
        return OwnDatasetView(
            id=dataset.id,
            owner_pseudonym=services.accounts.pseudonym(dataset.owner_id),
            state=dataset.state,
            node_id=node.id,
            node_name=node.name,
            withdrawal_reason=dataset.withdrawal_reason,
            withdrawal_chain=services.provenance.withdrawal_state(dataset.id),
            created_at=dataset.created_at,
            updated_at=dataset.updated_at,
            current_version_no=self.current_version(dataset).version_no,
            versions=[self._version_view(version) for version in versions],
        )

    # Lookups used by other features

    def get(self, dataset_id: uuid.UUID) -> Dataset:
        dataset = self._datasets.get(dataset_id)
        if dataset is None:
            raise NotFound("This dataset does not exist.")
        return dataset

    def get_own(self, dataset_id: uuid.UUID, *, lock: bool = False) -> Dataset:
        dataset = self._datasets.get(dataset_id, lock=lock)
        if dataset is None:
            raise NotFound("This dataset does not exist.")
        self._require_owner(dataset)
        return dataset

    def get_available(self, dataset_id: uuid.UUID) -> tuple[Dataset, DatasetVersion]:
        """A dataset that accepts new requests and jobs: Active, and its owner not suspended."""
        dataset = self.get(dataset_id)
        if not self.is_available(dataset):
            raise Gone("This dataset is no longer available", code="dataset_unavailable")
        return dataset, self.current_version(dataset)

    def is_available(self, dataset: Dataset) -> bool:
        return dataset.state is DatasetState.ACTIVE and not (
            self._context.services.accounts.is_suspended(dataset.owner_id)
        )

    def current_version(self, dataset: Dataset) -> DatasetVersion:
        version = self._datasets.version(dataset.current_version_id)
        if version is None:
            raise NotFound("This dataset has no version.")
        return version

    def version(self, version_id: uuid.UUID) -> DatasetVersion:
        version = self._datasets.version(version_id)
        if version is None:
            raise NotFound("This dataset version does not exist.")
        return version

    # Outcomes of blockchain writes

    def chain_confirmed(self, version_id: uuid.UUID) -> None:
        """List the dataset, or switch to the new version (FR-024)."""
        version = self.version(version_id)
        dataset = self._datasets.get(version.dataset_id, lock=True)
        assert dataset is not None
        move(version, DatasetState.ACTIVE)
        dataset.current_version_id = version.id
        dataset.updated_at = self._context.now
        if version.version_no == 1:
            move(dataset, DatasetState.ACTIVE)
            message = (
                f"“{version.title}” is registered on the blockchain and listed in the catalog."
            )
        else:
            message = f"Version {version.version_no} of “{version.title}” is now recorded."
        self._notify_owner(dataset, Event.REGISTRATION_CONFIRMED, message)

    def chain_failed(self, version_id: uuid.UUID) -> None:
        version = self.version(version_id)
        dataset = self.get(version.dataset_id)
        move(version, DatasetState.REGISTRATION_FAILED)
        if version.version_no == 1:
            move(dataset, DatasetState.REGISTRATION_FAILED)
        self._notify_owner(
            dataset,
            Event.REGISTRATION_FAILED,
            f"Version {version.version_no} of “{version.title}” could not be recorded on the "
            "blockchain. An Administrator can retry it.",
        )

    def chain_retry(self, version_id: uuid.UUID) -> None:
        """Prepare a failed registration for another attempt."""
        version = self.version(version_id)
        dataset = self.get(version.dataset_id)
        self._context.services.duplicates.check(
            self._candidate(version, dataset.id), dataset.owner_id
        )
        move(version, DatasetState.PENDING_CHAIN)
        if version.version_no == 1:
            move(dataset, DatasetState.PENDING_CHAIN)

    def remove_duplicate(self, version_id: uuid.UUID) -> None:
        """Remove a version that the contract refused as a duplicate (FR-034b)."""
        version = self.version(version_id)
        dataset = self.get(version.dataset_id)
        if version.version_no == 1:
            self._datasets.delete(dataset, version)
        else:
            self._datasets.delete_version(version)

    # Internals

    def _build_version(
        self,
        form: DatasetForm,
        node: OwnerNode,
        dataset_id: uuid.UUID,
        version_no: int,
        note: str | None,
        previous: DatasetVersion | None = None,
    ) -> DatasetVersion:
        services = self._context.services
        subject = services.admin.subject_area(form.subject_code)
        unchanged_subject = previous is not None and previous.subject_code == form.subject_code
        if subject is None or not (subject.active or unchanged_subject):
            raise field_error("subjectCode", "Choose a subject area from the list.")
        facts = services.nodes.facts(node, form.dataset_handle)
        version = DatasetVersion(
            id=uuid.uuid4(),
            dataset_id=dataset_id,
            version_no=version_no,
            state=DatasetState.PENDING_CHAIN,
            title=form.title,
            description=form.description,
            languages=[language.value for language in form.languages],
            subject_code=form.subject_code,
            task_type=form.task_type,
            provenance_notes=form.provenance_notes,
            declared_owner_name=form.declared_owner_name,
            dataset_handle=facts.handle,
            file_format=facts.file_format,
            file_size_bytes=facts.file_size_bytes,
            example_count=facts.example_count,
            label_names=facts.label_names,
            file_hash=facts.file_hash,
            version_note=note,
            duplicate_key=duplicate_key(form.title, form.declared_owner_name),
            created_at=self._context.now,
        )
        version.fingerprint = fingerprint(version)
        if previous is not None:
            self._refuse_unchanged(form, version, previous)
        version.license = services.licenses.attach(
            dataset_version_id=version.id,
            dataset_id=dataset_id,
            title=version.title,
            version_no=version_no,
            template_version_id=form.license_template_id,
            additional_conditions=form.additional_conditions,
        )
        return version

    @staticmethod
    def _refuse_unchanged(
        form: DatasetForm, version: DatasetVersion, previous: DatasetVersion
    ) -> None:
        """An edit must change the description or the license (FR-026).

        The attribution statement contains the version number, so the license is compared by
        what the owner chose rather than by its reference.
        """
        same_license = previous.license.template_version_id == form.license_template_id and (
            previous.license.additional_conditions or ""
        ) == (form.additional_conditions or "")
        if version.fingerprint == previous.fingerprint and same_license:
            raise Conflict("No changes were found", code="no_changes")

    def _refuse_duplicate(
        self, version: DatasetVersion, owner_id: uuid.UUID, dataset_id: uuid.UUID | None = None
    ) -> None:
        duplicates = self._context.services.duplicates
        duplicates.check(self._candidate(version, dataset_id), owner_id)
        if dataset_id is not None:
            return
        try:
            registered = self._context.container.chain.fingerprint_exists(version.fingerprint)
        except ChainUnavailable:
            return  # The contract repeats this check when the registration is sent.
        if registered:
            raise Conflict(duplicates.message(None, owner_id), code="duplicate_dataset")

    @staticmethod
    def _candidate(version: DatasetVersion, dataset_id: uuid.UUID | None) -> Candidate:
        return Candidate(version.fingerprint, version.duplicate_key, version.file_hash, dataset_id)

    def _save_version(self, version: DatasetVersion) -> None:
        self._context.session.add(version)
        self._context.session.flush()

    def _require_owner(self, dataset: Dataset) -> None:
        if dataset.owner_id != self._context.caller.account_id:
            raise Forbidden("This dataset belongs to another owner.")

    def _notify_owner(self, dataset: Dataset, event: Event, message: str) -> None:
        self._context.services.notifications.notify(
            dataset.owner_id, event, message, related_type="dataset", related_id=dataset.id
        )

    def _version_view(self, version: DatasetVersion) -> OwnVersionView:
        services = self._context.services
        subject = services.admin.subject_area(version.subject_code)
        return OwnVersionView(
            version_no=version.version_no,
            state=version.state,
            title=version.title,
            description=version.description,
            languages=version.languages,
            subject_code=version.subject_code,
            subject_area=subject.name if subject else version.subject_code,
            task_type=version.task_type,
            provenance_notes=version.provenance_notes,
            declared_owner_name=version.declared_owner_name,
            dataset_handle=version.dataset_handle,
            file_format=version.file_format,
            file_size_bytes=version.file_size_bytes,
            example_count=version.example_count,
            label_names=version.label_names,
            version_note=version.version_note,
            fingerprint=version.fingerprint,
            license=describe_license(version.license),
            chain=services.provenance.version_state(version.id),
            created_at=version.created_at,
        )
