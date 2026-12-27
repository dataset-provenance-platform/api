import uuid
from datetime import timedelta

from sqlalchemy import exists, select
from sqlalchemy.orm import aliased

from app.core.context import Context
from app.core.states import ChainEvent, ChainState, move
from app.integrations.chain import ChainUnavailable, ContractReverted, Receipt
from app.modules.audit.actions import Action
from app.modules.notifications.events import Event
from app.modules.provenance.models import BlockchainRecord
from app.modules.provenance.service import label

_VERSION_EVENTS = (ChainEvent.REGISTER_DATASET, ChainEvent.RECORD_VERSION)


class Outbox:
    """Sends saved records to the contract, each at most once (FR-069, FR-070).

    A record goes through two transactions. `prepare` signs it and stores the hash; `submit`
    sends it and stores the receipt. After a crash between the two, the stored hash shows
    whether the write already reached the chain.
    """

    def __init__(self, context: Context) -> None:
        self._context = context
        self._session = context.session
        self._chain = context.container.chain

    def due(self) -> list[uuid.UUID]:
        """Pending records whose time has come and that have no earlier one before them."""
        earlier = aliased(BlockchainRecord)
        blocked = exists().where(
            earlier.dataset_id == BlockchainRecord.dataset_id,
            earlier.state == ChainState.PENDING,
            earlier.sequence < BlockchainRecord.sequence,
        )
        return list(
            self._session.scalars(
                select(BlockchainRecord.id)
                .where(BlockchainRecord.state == ChainState.PENDING)
                .where(BlockchainRecord.next_attempt_at <= self._context.now)
                .where(~blocked)
                .order_by(BlockchainRecord.sequence)
            )
        )

    def prepare(self, record_id: uuid.UUID) -> bool:
        """Sign the transaction. Returns True when it is ready to be sent."""
        record = self._lock(record_id)
        if record is None:
            return False
        try:
            if record.transaction_hash and not self._is_stale(record):
                return True
            signed = self._chain.sign(record.event, record.arguments)
        except ContractReverted as error:
            self._reverted(record, error)
            return False
        except ChainUnavailable as error:
            self._attempt_failed(record, f"Blockchain unavailable: {error}")
            return False
        record.transaction_hash = signed.hash
        record.signed_transaction = signed.raw
        record.nonce = signed.nonce
        return True

    def submit(self, record_id: uuid.UUID) -> None:
        record = self._lock(record_id)
        if record is None or not record.transaction_hash or not record.signed_transaction:
            return
        record.submitted_at = record.submitted_at or self._context.now
        try:
            receipt = self._chain.receipt(record.transaction_hash)
            if receipt is None:
                self._chain.send(record.signed_transaction)
                receipt = self._chain.receipt(record.transaction_hash)
        except ContractReverted as error:
            self._reverted(record, error)
            return
        except ChainUnavailable as error:
            self._attempt_failed(record, f"Blockchain unavailable: {error}")
            return
        if receipt is None:
            # Sent, but not in a block yet. This is waiting, not a failed attempt.
            record.next_attempt_at = self._context.now + timedelta(
                seconds=self._context.settings.chain_poll_seconds
            )
        elif receipt.succeeded:
            self._confirmed(record, receipt)
        else:
            self._failed(record, "The transaction was reverted by the contract")

    def _is_stale(self, record: BlockchainRecord) -> bool:
        """True when another transaction used this nonce, so this one can never be mined."""
        assert record.transaction_hash is not None and record.nonce is not None
        if self._chain.receipt(record.transaction_hash):
            return False
        return self._chain.next_nonce() > record.nonce

    def _lock(self, record_id: uuid.UUID) -> BlockchainRecord | None:
        return self._session.scalar(
            select(BlockchainRecord)
            .where(BlockchainRecord.id == record_id)
            .where(BlockchainRecord.state == ChainState.PENDING)
            .with_for_update(skip_locked=True)
        )

    def _confirmed(self, record: BlockchainRecord, receipt: Receipt) -> None:
        move(record, ChainState.CONFIRMED)
        record.block_number = receipt.block_number
        record.gas_used = receipt.gas_used
        record.confirmed_at = self._context.now
        record.failure_reason = None
        if record.event in _VERSION_EVENTS and record.dataset_version_id:
            self._context.services.datasets.chain_confirmed(record.dataset_version_id)

    def _attempt_failed(self, record: BlockchainRecord, reason: str) -> None:
        delays = self._context.settings.chain_retry_delays
        record.failure_reason = reason
        if record.retry_count >= len(delays):
            self._failed(record, reason)
            return
        delay = delays[record.retry_count]
        record.next_attempt_at = self._context.now + timedelta(seconds=delay)
        record.retry_count += 1

    def _reverted(self, record: BlockchainRecord, error: ContractReverted) -> None:
        if error.is_duplicate and record.dataset_version_id:
            self._remove_duplicate(record)
        else:
            self._failed(record, f"The contract refused the transaction: {error.error}")

    def _failed(self, record: BlockchainRecord, reason: str) -> None:
        services = self._context.services
        move(record, ChainState.FAILED)
        record.failure_reason = reason
        services.audit.record(
            Action.TRANSACTION_FAILED,
            outcome="Failed",
            target=str(record.id),
            reason=reason,
            event=record.event,
        )
        services.notifications.notify_administrators(
            Event.TRANSACTION_FAILED,
            f"A blockchain transaction failed ({label(record)}). Reason: {reason}",
            related_type="blockchain-record",
            related_id=record.id,
        )
        if record.event in _VERSION_EVENTS and record.dataset_version_id:
            services.datasets.chain_failed(record.dataset_version_id)

    def _remove_duplicate(self, record: BlockchainRecord) -> None:
        """The contract already holds this fingerprint: undo the submission (FR-034b)."""
        services = self._context.services
        version_id = record.dataset_version_id
        assert version_id is not None
        version = services.datasets.version(version_id)
        owner_id = services.datasets.get(version.dataset_id).owner_id
        services.audit.record(
            Action.DUPLICATE_BLOCKED,
            outcome="Refused",
            actor_pseudonym=services.accounts.pseudonym(owner_id),
            target=str(version.dataset_id),
            matchType="fingerprint",
            foundBy="smart contract",
        )
        services.notifications.notify(
            owner_id,
            Event.DUPLICATE_BLOCKED,
            f"Your submission “{version.title}” was blocked. "
            f"{services.duplicates.message(None, owner_id)}",
        )
        self._session.delete(record)
        self._session.flush()
        services.datasets.remove_duplicate(version_id)
