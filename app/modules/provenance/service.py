import uuid
from collections.abc import Iterable
from typing import Any

from sqlalchemy import Select, func, or_, select

from app.core.context import Context
from app.core.errors import Conflict, Gone, NotFound, UpstreamUnavailable
from app.core.hashing import chain_id, pseudonym_hash
from app.core.pagination import paginate
from app.core.schemas import PAGE_SIZE, ChainView, Page
from app.core.states import (
    ChainEvent,
    ChainState,
    DatasetState,
    ModelRequestState,
    RequestState,
    Role,
    move,
)
from app.integrations.chain import ChainUnavailable
from app.modules.audit.actions import Action
from app.modules.audit.service import day_range
from app.modules.datasets.fingerprint import fingerprint
from app.modules.datasets.models import DatasetVersion
from app.modules.jobs.models import TrainingJob
from app.modules.licenses.service import license_reference
from app.modules.notifications.events import Event
from app.modules.provenance.models import BlockchainRecord
from app.modules.provenance.schemas import (
    ChainCheck,
    RecordFilter,
    RecordView,
    References,
    Timeline,
    TimelineEntry,
    Verification,
    VerificationOutcome,
)
from app.modules.requests.models import AccessRequest

DATASET_EVENTS = (
    ChainEvent.REGISTER_DATASET,
    ChainEvent.RECORD_VERSION,
    ChainEvent.SET_DATASET_STATUS,
)


def label(record: BlockchainRecord) -> str:
    arguments = record.arguments
    match record.event:
        case ChainEvent.REGISTER_DATASET:
            return "Dataset registered"
        case ChainEvent.RECORD_VERSION:
            return f"Version {arguments['versionNo']} recorded"
        case ChainEvent.SET_DATASET_STATUS:
            return f"Dataset status: {arguments['status']}"
        case ChainEvent.RECORD_DECISION:
            return f"Access request: {arguments['decision']}"
        case ChainEvent.RECORD_JOB_EVENT:
            return f"Training job: {arguments['eventType']}"
        case ChainEvent.RECORD_MODEL_DECISION:
            return f"Researcher's model: {arguments['decision']}"


class ProvenanceService:
    """Queues every on-chain event and reads the history back (3.2.9)."""

    def __init__(self, context: Context) -> None:
        self._context = context
        self._session = context.session

    # Writing: records are saved as Pending in the caller's transaction; the worker sends them.

    def record_registration(self, version: DatasetVersion, owner_pseudonym: str) -> None:
        self._queue(
            ChainEvent.REGISTER_DATASET,
            version.dataset_id,
            {
                "datasetId": chain_id(version.dataset_id),
                "fingerprint": version.fingerprint,
                "licenseRef": version.license.license_reference,
                "ownerRef": pseudonym_hash(owner_pseudonym),
            },
            dataset_version_id=version.id,
        )

    def record_version(self, version: DatasetVersion) -> None:
        self._queue(
            ChainEvent.RECORD_VERSION,
            version.dataset_id,
            {
                "datasetId": chain_id(version.dataset_id),
                "fingerprint": version.fingerprint,
                "licenseRef": version.license.license_reference,
                "versionNo": version.version_no,
            },
            dataset_version_id=version.id,
        )

    def record_withdrawal(self, version: DatasetVersion) -> None:
        self._queue(
            ChainEvent.SET_DATASET_STATUS,
            version.dataset_id,
            {"datasetId": chain_id(version.dataset_id), "status": "Withdrawn"},
            dataset_version_id=version.id,
        )

    def record_decision(self, request: AccessRequest) -> None:
        approved = request.state is RequestState.APPROVED and request.expires_at is not None
        pseudonym = self._context.services.accounts.pseudonym(request.researcher_id)
        self._queue(
            ChainEvent.RECORD_DECISION,
            request.dataset_id,
            {
                "requestId": chain_id(request.id),
                "datasetId": chain_id(request.dataset_id),
                "researcherRef": pseudonym_hash(pseudonym),
                "decision": request.state.value,
                "licenseRef": request.accepted_license_reference,
                "expiresAt": int(request.expires_at.timestamp())
                if approved and request.expires_at
                else 0,
            },
            access_request_id=request.id,
        )

    def record_model_decision(
        self, request: AccessRequest, model_ref: str, decision: ModelRequestState
    ) -> None:
        """Sent after the access decision, because records of a dataset keep their order."""
        self._queue(
            ChainEvent.RECORD_MODEL_DECISION,
            request.dataset_id,
            {
                "requestId": chain_id(request.id),
                "modelRef": model_ref,
                "decision": decision.value,
            },
            access_request_id=request.id,
        )

    def record_job_event(
        self, job: TrainingJob, requests: Iterable[AccessRequest], event_type: str
    ) -> None:
        """One event per dataset the job uses, so each dataset has a complete history."""
        for request in requests:
            self._queue(
                ChainEvent.RECORD_JOB_EVENT,
                request.dataset_id,
                {
                    "jobId": chain_id(job.id),
                    "requestId": chain_id(request.id),
                    "eventType": event_type,
                    "resultHash": job.result_hash if event_type == "Completed" else None,
                },
                training_job_id=job.id,
            )

    def _queue(
        self, event: ChainEvent, dataset_id: uuid.UUID, arguments: dict[str, Any], **target: Any
    ) -> None:
        now = self._context.now
        self._session.add(
            BlockchainRecord(
                event=event,
                dataset_id=dataset_id,
                arguments=arguments,
                state=ChainState.PENDING,
                next_attempt_at=now,
                created_at=now,
                **target,
            )
        )
        self._session.flush()

    # State shown next to actions that write to the blockchain (UI-7)

    def version_state(self, version_id: uuid.UUID) -> ChainView | None:
        return self._latest(
            BlockchainRecord.dataset_version_id == version_id,
            BlockchainRecord.event != ChainEvent.SET_DATASET_STATUS,
        )

    def withdrawal_state(self, dataset_id: uuid.UUID) -> ChainView | None:
        return self._latest(
            BlockchainRecord.dataset_id == dataset_id,
            BlockchainRecord.event == ChainEvent.SET_DATASET_STATUS,
        )

    def decision_state(self, request_id: uuid.UUID) -> ChainView | None:
        return self._latest(
            BlockchainRecord.access_request_id == request_id,
            BlockchainRecord.event == ChainEvent.RECORD_DECISION,
        )

    def model_state(self, request_id: uuid.UUID, model_ref: str) -> ChainView | None:
        return self._latest(
            BlockchainRecord.access_request_id == request_id,
            BlockchainRecord.event == ChainEvent.RECORD_MODEL_DECISION,
            BlockchainRecord.arguments["modelRef"].astext == model_ref,
        )

    def job_states(self, job_id: uuid.UUID) -> list[ChainView]:
        records = self._session.scalars(
            select(BlockchainRecord)
            .where(BlockchainRecord.training_job_id == job_id)
            .order_by(BlockchainRecord.sequence)
        )
        return [self._chain_view(record) for record in records]

    def _latest(self, *conditions: Any) -> ChainView | None:
        record = self._session.scalar(
            select(BlockchainRecord)
            .where(*conditions)
            .order_by(BlockchainRecord.sequence.desc())
            .limit(1)
        )
        return self._chain_view(record) if record else None

    @staticmethod
    def _chain_view(record: BlockchainRecord) -> ChainView:
        return ChainView(
            state=record.state,
            transaction_hash=record.transaction_hash
            if record.state is ChainState.CONFIRMED
            else None,
            block_number=record.block_number,
            confirmed_at=record.confirmed_at,
            failure_reason=record.failure_reason if record.state is ChainState.FAILED else None,
        )

    # Reading

    def timeline(self, dataset_id: uuid.UUID, page: int) -> Timeline:
        """The history a caller may see: everything, or a Researcher's part of it (FR-072)."""
        services, caller = self._context.services, self._context.caller
        dataset = services.datasets.get(dataset_id)
        query = (
            select(BlockchainRecord, AccessRequest, TrainingJob)
            .outerjoin(AccessRequest, AccessRequest.id == BlockchainRecord.access_request_id)
            .outerjoin(TrainingJob, TrainingJob.id == BlockchainRecord.training_job_id)
            .where(BlockchainRecord.dataset_id == dataset_id)
            .order_by(BlockchainRecord.sequence.desc())
        )
        full_view = caller.role is Role.ADMIN or dataset.owner_id == caller.account_id
        if not full_view:
            query = self._limit_to_researcher(query, dataset.state is DatasetState.ACTIVE)
        rows, total = paginate(self._session, query, page)
        if not total:
            raise Gone("This dataset is no longer available", code="dataset_unavailable")
        items = []
        for record, request, job in rows:
            researcher_id = request.researcher_id if request else job.researcher_id if job else None
            items.append(
                TimelineEntry(
                    id=record.id,
                    label=label(record),
                    event=record.event,
                    state=record.state,
                    recorded_at=record.confirmed_at or record.created_at,
                    transaction_hash=self._chain_view(record).transaction_hash,
                    block_number=record.block_number,
                    researcher_pseudonym=services.accounts.pseudonym(researcher_id)
                    if researcher_id
                    else None,
                    job_id=job.id if job else None,
                    result_hash=record.arguments.get("resultHash"),
                    model_reference=record.arguments.get("modelRef"),
                )
            )
        title = services.datasets.current_version(dataset).title
        return Timeline(
            dataset_id=dataset_id,
            title=title,
            items=items,
            page=page,
            page_size=PAGE_SIZE,
            total=total,
        )

    def _limit_to_researcher(self, query: Select, dataset_is_active: bool) -> Select:
        caller_id = self._context.caller.account_id
        visible = [
            AccessRequest.researcher_id == caller_id,
            TrainingJob.researcher_id == caller_id,
        ]
        if dataset_is_active:
            visible.append(BlockchainRecord.event.in_(DATASET_EVENTS))
        return query.where(or_(*visible)).where(BlockchainRecord.state == ChainState.CONFIRMED)

    def verify(self, dataset_id: uuid.UUID) -> Verification:
        """Recompute the references from stored data and compare them with the chain (FR-073)."""
        services = self._context.services
        dataset = services.datasets.get(dataset_id)
        is_owner = dataset.owner_id == self._context.caller.account_id
        if not is_owner and self._context.caller.role is not Role.ADMIN:
            services.datasets.get_available(dataset_id)
        version = services.datasets.current_version(dataset)
        if version.state is not DatasetState.ACTIVE:
            raise Conflict(
                "This dataset is not recorded on the blockchain yet.", code="not_recorded"
            )
        template = version.license.template
        computed = References(
            fingerprint=fingerprint(version),
            license_reference=license_reference(
                template.code,
                template.version,
                version.license.attribution_statement,
                version.license.additional_conditions,
            ),
            version_no=version.version_no,
        )
        try:
            found = self._context.container.chain.get_dataset(chain_id(dataset.id))
        except ChainUnavailable as error:
            raise UpstreamUnavailable(
                "Verification unavailable, try again later", code="verification_unavailable"
            ) from error
        on_chain = References(
            fingerprint=found.fingerprint if found else None,
            license_reference=found.license_reference if found else None,
            version_no=found.version_no if found else None,
        )
        matches = computed == on_chain
        if not matches:
            services.audit.record(
                Action.VERIFICATION_MISMATCH,
                outcome="Mismatch",
                target=str(dataset.id),
                computed=computed.model_dump(),
                onChain=on_chain.model_dump(),
            )
            services.notifications.notify_administrators(
                Event.VERIFICATION_MISMATCH,
                f"Verification found a mismatch for dataset {dataset.id}.",
                related_type="dataset",
                related_id=dataset.id,
            )
        return Verification(
            outcome=VerificationOutcome.VERIFIED if matches else VerificationOutcome.MISMATCH,
            computed=computed,
            on_chain=on_chain,
            checked_at=self._context.now,
        )

    # Administration

    def records(self, filters: RecordFilter, page: int) -> Page[RecordView]:
        query = select(BlockchainRecord).order_by(BlockchainRecord.sequence.desc())
        if filters.event:
            query = query.where(BlockchainRecord.event == filters.event)
        if filters.state:
            query = query.where(BlockchainRecord.state == filters.state)
        first, after = day_range(filters.date_from, filters.date_to)
        if first:
            query = query.where(BlockchainRecord.created_at >= first)
        if after:
            query = query.where(BlockchainRecord.created_at < after)
        rows, total = paginate(self._session, query, page)
        return Page(items=[self.record_view(row) for (row,) in rows], page=page, total=total)

    @staticmethod
    def record_view(record: BlockchainRecord) -> RecordView:
        return RecordView(
            id=record.id,
            sequence=record.sequence,
            event=record.event,
            label=label(record),
            state=record.state,
            dataset_id=record.dataset_id,
            transaction_hash=record.transaction_hash,
            block_number=record.block_number,
            gas_used=record.gas_used,
            retry_count=record.retry_count,
            failure_reason=record.failure_reason,
            created_at=record.created_at,
            submitted_at=record.submitted_at,
            confirmed_at=record.confirmed_at,
        )

    def retry(self, record_id: uuid.UUID) -> BlockchainRecord:
        """Queue a Failed record again on an Administrator's request (FR-070)."""
        record = self._session.get(BlockchainRecord, record_id, with_for_update=True)
        if record is None:
            raise NotFound("This blockchain record does not exist.")
        if record.state is not ChainState.FAILED:
            raise Conflict(f"This record is {record.state}. Only Failed records can be retried.")
        if record.event in (ChainEvent.REGISTER_DATASET, ChainEvent.RECORD_VERSION):
            assert record.dataset_version_id is not None
            self._context.services.datasets.chain_retry(record.dataset_version_id)
        move(record, ChainState.PENDING)
        record.retry_count, record.failure_reason = 0, None
        record.next_attempt_at = self._context.now
        self._context.services.audit.record(Action.TRANSACTION_RETRY, target=str(record.id))
        return record

    def counts(self) -> dict[ChainState, int]:
        rows = self._session.execute(
            select(BlockchainRecord.state, func.count()).group_by(BlockchainRecord.state)
        )
        found = {state: count for state, count in rows}
        return {state: found.get(state, 0) for state in ChainState}

    def confirmed_records(self) -> list[BlockchainRecord]:
        return list(
            self._session.scalars(
                select(BlockchainRecord)
                .where(BlockchainRecord.state == ChainState.CONFIRMED)
                .order_by(BlockchainRecord.sequence)
            )
        )

    def compare_with_chain(self) -> ChainCheck:
        """Check that every Confirmed record exists on-chain, and nothing else does."""
        try:
            on_chain = self._context.container.chain.event_transactions()
        except ChainUnavailable as error:
            raise UpstreamUnavailable("The blockchain node did not respond.") from error
        recorded = {record.transaction_hash or "" for record in self.confirmed_records()}
        missing, unknown = sorted(recorded - on_chain), sorted(on_chain - recorded)
        self._context.services.audit.record(
            Action.CHAIN_CHECK,
            outcome="Mismatch" if missing or unknown else "Success",
            missing=len(missing),
            unknown=len(unknown),
        )
        return ChainCheck(
            confirmed_records=len(recorded),
            transactions_on_chain=len(on_chain),
            missing_on_chain=missing,
            unknown_to_platform=unknown,
            consistent=not missing and not unknown,
        )
