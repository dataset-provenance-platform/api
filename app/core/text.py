"""Text rules shared by several features."""

import re
import unicodedata
from typing import Annotated

from pydantic import AfterValidator, BeforeValidator, StringConstraints

_EMAIL = re.compile(r"[^\s@]+@[^\s@]+\.[^\s@]+")
_URL = re.compile(
    r"(https?://|www\.)\S+|\b[a-z0-9-]+\.(com|org|net|edu|gov|io|et|info|co|me|app|dev)\b", re.I
)
_PHONE_CANDIDATE = re.compile(r"(?<![\d,.])\+?\(?\d[\d\s().-]{7,}\d")
_GROUPED_NUMBER = re.compile(r"\d{1,3}([ ,.]\d{3})+")
_YEARS = re.compile(r"(19|20)\d{2}\D+(19|20)\d{2}")


def nfc(value: str) -> str:
    return unicodedata.normalize("NFC", value)


def collapse(value: str) -> str:
    """NFC text, trimmed and single-spaced: the form used for fingerprints."""
    return " ".join(nfc(value).split())


def _clean(value: object) -> object:
    return nfc(value).strip() if isinstance(value, str) else value


def _is_phone(candidate: str) -> bool:
    text = candidate.strip()
    if _GROUPED_NUMBER.fullmatch(text) or _YEARS.fullmatch(text):
        return False
    if re.match(r"(19|20)\d{2}-\d{2}-\d{2}", text):
        return False
    return 9 <= len(re.sub(r"\D", "", text)) <= 15


def contains_contact_details(value: str) -> bool:
    """True when text holds an email address, a web address or a phone number (FR-015)."""
    if _EMAIL.search(value) or _URL.search(value):
        return True
    return any(_is_phone(match.group()) for match in _PHONE_CANDIDATE.finditer(value))


def _refuse_contact_details(value: str) -> str:
    if contains_contact_details(value):
        raise ValueError(
            "Remove contact details. Email addresses, links and phone numbers are not allowed here."
        )
    return value


def text(minimum: int, maximum: int) -> type[str]:
    """Free text that is trimmed and normalized before its length is checked."""
    return Annotated[  # type: ignore[return-value]
        str, BeforeValidator(_clean), StringConstraints(min_length=minimum, max_length=maximum)
    ]


def shared_text(minimum: int, maximum: int) -> type[str]:
    """Free text the other party will read, so contact details are refused."""
    return Annotated[text(minimum, maximum), AfterValidator(_refuse_contact_details)]  # type: ignore[return-value]


def like_pattern(keyword: str) -> str:
    """A LIKE pattern that treats the keyword literally."""
    escaped = re.sub(r"([\\%_])", r"\\\1", nfc(keyword).strip())
    return f"%{escaped}%"
