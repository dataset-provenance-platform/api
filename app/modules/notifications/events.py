"""The events users are told about (Table 3.38)."""

from enum import StrEnum


class Event(StrEnum):
    REGISTRATION_CONFIRMED = "registration-confirmed"
    REGISTRATION_FAILED = "registration-failed"
    DUPLICATE_BLOCKED = "duplicate-blocked"
    REQUEST_RECEIVED = "request-received"
    REQUEST_WITHDRAWN = "request-withdrawn"
    REQUEST_DECIDED = "request-decided"
    REQUEST_ENDED = "request-ended"
    MODEL_RECEIVED = "model-received"
    MODEL_DECIDED = "model-decided"
    JOB_STARTED_ON_DATASET = "job-started-on-dataset"
    JOB_STATE = "job-state"
    DATASET_UNAVAILABLE = "dataset-unavailable"
    TRANSACTION_FAILED = "transaction-failed"
    VERIFICATION_MISMATCH = "verification-mismatch"
