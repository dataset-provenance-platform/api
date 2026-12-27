"""The metadata fingerprint (FR-021) and the duplicate key (3.2.4.2)."""

import unicodedata
from typing import Protocol

from app.core.hashing import canonical_hash
from app.core.text import collapse


class Description(Protocol):
    title: str
    description: str
    languages: list[str]
    subject_code: str
    task_type: str
    provenance_notes: str
    declared_owner_name: str
    file_format: str
    example_count: int
    label_names: list[str]


def fingerprint(d: Description) -> str:
    """SHA-256 of the canonical description. Lists are sorted because their order has no meaning."""
    return canonical_hash(
        {
            "title": collapse(d.title),
            "description": collapse(d.description),
            "languages": sorted(collapse(item) for item in d.languages),
            "subjectArea": collapse(d.subject_code),
            "taskType": collapse(d.task_type),
            "provenanceNotes": collapse(d.provenance_notes),
            "declaredOwnerName": collapse(d.declared_owner_name),
            "format": collapse(d.file_format),
            "exampleCount": d.example_count,
            "labelNames": sorted(collapse(item) for item in d.label_names),
        }
    )


def _plain(value: str) -> str:
    without_punctuation = "".join(
        " " if unicodedata.category(character).startswith("P") else character
        for character in collapse(value).lower()
    )
    return collapse(without_punctuation)


def duplicate_key(title: str, declared_owner_name: str) -> str:
    """Title and declared owner in lower case, without punctuation or extra spaces."""
    return f"{_plain(title)}|{_plain(declared_owner_name)}"
