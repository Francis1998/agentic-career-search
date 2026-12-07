"""Field validators shared by the contact and interview schemas.

Every validator raises :class:`~pydantic_core.PydanticCustomError`, so invalid input is
the standard ``422`` list with a stable ``type`` (``text_control_characters``,
``url_invalid``, ``email_invalid``, ``phone_invalid``, ``tag_invalid``,
``timezone_invalid`` ...).
"""

from __future__ import annotations

import re
from urllib.parse import urlsplit

from pydantic_core import PydanticCustomError

from autoapply_agent.services.cron import CronError, load_zone

MAX_TAGS = 20
MAX_TAG_CHARS = 40
_TAG = re.compile(rf"[a-z0-9][a-z0-9_.+-]{{0,{MAX_TAG_CHARS - 1}}}")
_EMAIL_LOCAL = re.compile(r"[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+(?:\.[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+)*")
_EMAIL_DOMAIN = re.compile(
    r"(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
)
_PHONE = re.compile(r"\+?[0-9 ().\-/]+(?:\s*(?:x|ext\.?)\s*[0-9]{1,8})?", re.IGNORECASE)
_URL_FORBIDDEN = re.compile(r"[\x00-\x20\x7f\\]")


def clean_text(value: str | None, *, multiline: bool) -> str | None:
    """Strip whitespace (blank becomes None) and refuse control characters.

    Tabs are allowed everywhere, line breaks only in multi-line fields such as notes.
    """

    if value is None:
        return None
    allowed = frozenset("\t\n\r") if multiline else frozenset("\t")
    if any((ord(char) < 32 or ord(char) == 127) and char not in allowed for char in value):
        kind = "control characters" if multiline else "line breaks or control characters"
        raise PydanticCustomError(
            "text_control_characters", "must not contain {kind}", {"kind": kind}
        )
    return value.strip() or None


def visible_text(value: str) -> str:
    """A required one-line text such as a contact's name (at least one visible character)."""

    cleaned = clean_text(value, multiline=False)
    if cleaned is None:
        raise PydanticCustomError("text_blank", "must contain a visible character")
    return cleaned


def http_url(value: str | None) -> str | None:
    """Accept only absolute ``http``/``https`` URLs with a host and no embedded credentials."""

    if value is None:
        return None
    candidate = value.strip()
    if not candidate:
        return None
    problem = "must be an absolute http or https URL"
    if _URL_FORBIDDEN.search(candidate):
        raise PydanticCustomError("url_invalid", problem + " without spaces or control characters")
    try:
        parts = urlsplit(candidate)
        host = parts.hostname
        port = parts.port  # ValueError for a non-numeric or out-of-range port
        has_credentials = parts.username is not None or parts.password is not None
    except ValueError:
        raise PydanticCustomError("url_invalid", problem) from None
    if parts.scheme.lower() not in {"http", "https"} or not host or port == 0:
        raise PydanticCustomError("url_invalid", problem)
    if has_credentials:
        raise PydanticCustomError("url_invalid", "must not contain a user name or password")
    return candidate


def email_address(value: str | None) -> str | None:
    """A plain ``local@domain.tld`` address (ASCII; the domain is lower-cased)."""

    cleaned = clean_text(value, multiline=False)
    if cleaned is None:
        return None
    local, separator, domain = cleaned.rpartition("@")
    if (
        not separator
        or len(local) > 64
        or not _EMAIL_LOCAL.fullmatch(local)
        or len(domain) > 253
        or not _EMAIL_DOMAIN.fullmatch(domain)
    ):
        raise PydanticCustomError(
            "email_invalid", "must be an e-mail address such as name@example.com"
        )
    return f"{local}@{domain.lower()}"


def phone_number(value: str | None) -> str | None:
    """Digits with optional ``+``, spaces, ``()``, ``.``, ``-``, ``/`` and an extension."""

    cleaned = clean_text(value, multiline=False)
    if cleaned is None:
        return None
    if not _PHONE.fullmatch(cleaned) or sum(char.isdigit() for char in cleaned) < 3:
        raise PydanticCustomError(
            "phone_invalid", "must be a phone number such as +1 415 555 0100 (ext 12)"
        )
    return cleaned


def tag_list(values: list[str] | None) -> list[str] | None:
    """Normalize tags: trimmed, lower-case, inner spaces as ``-``, de-duplicated in order."""

    if values is None:
        return None
    tags: list[str] = []
    for raw in values:
        tag = "-".join(raw.strip().lower().split())
        if not _TAG.fullmatch(tag):
            raise PydanticCustomError(
                "tag_invalid",
                "tags are 1-{limit} characters: letters, digits, '-', '_', '.' or '+', "
                "starting with a letter or digit",
                {"limit": MAX_TAG_CHARS},
            )
        if tag not in tags:
            tags.append(tag)
    if len(tags) > MAX_TAGS:
        raise PydanticCustomError("tag_invalid", "at most {limit} tags", {"limit": MAX_TAGS})
    return tags or None


def zone_name(value: str) -> str:
    """Accept IANA time zone names only (``America/Los_Angeles``, ``UTC`` ...).

    ``UTC`` is accepted without consulting the time zone database.
    """

    if value == "UTC":
        return value
    try:
        load_zone(value)
    except CronError as exc:
        raise PydanticCustomError("timezone_invalid", "{reason}", {"reason": str(exc)}) from None
    return value
