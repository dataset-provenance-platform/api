import uuid
from datetime import date
from enum import StrEnum

from app.core.schemas import Body, Schema, UtcTime
from app.core.states import ChainEvent, ChainState


class TimelineEntry(Schema):
    """One on-chain event of a dataset (FR-071). Other parties appear under a pseudonym."""

    id: uuid.UUID
    label: str
    event: ChainEvent
    state: ChainState
    recorded_at: UtcTime
    transaction_hash: str | None
    block_number: int | None
    researcher_pseudonym: str | None = None
    job_id: uuid.UUID | None = None
    result_hash: str | None = None
    # Fingerprint of a researcher's own model
    model_reference: str | None = None


class Timeline(Schema):
    dataset_id: uuid.UUID
    title: str
    items: list[TimelineEntry]
    page: int
    page_size: int
    total: int


class VerificationOutcome(StrEnum):
    VERIFIED = "Verified"
    MISMATCH = "Mismatch"


class References(Schema):
    fingerprint: str | None
    license_reference: str | None
    version_no: int | None


class Verification(Schema):
    outcome: VerificationOutcome
    computed: References
    on_chain: References
    checked_at: UtcTime


class RecordFilter(Body):
    event: ChainEvent | None = None
    state: ChainState | None = None
    date_from: date | None = None
    date_to: date | None = None


class RecordView(Schema):
    """A blockchain record as an Administrator sees it (FR-075)."""

    id: uuid.UUID
    sequence: int
    event: ChainEvent
    label: str
    state: ChainState
    dataset_id: uuid.UUID
    transaction_hash: str | None
    block_number: int | None
    gas_used: int | None
    retry_count: int
    failure_reason: str | None
    created_at: UtcTime
    submitted_at: UtcTime | None
    confirmed_at: UtcTime | None


class ChainCheck(Schema):
    """Differences between the platform's records and the events on the blockchain."""

    confirmed_records: int
    transactions_on_chain: int
    missing_on_chain: list[str]
    unknown_to_platform: list[str]
    consistent: bool
