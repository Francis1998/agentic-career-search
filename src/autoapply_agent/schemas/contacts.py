"""Pydantic schemas for the contacts book (``/contacts``, ``/applications/{id}/contacts``)."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from pydantic_core import PydanticCustomError

from autoapply_agent.db.models import (
    ApplicationContact,
    Contact,
    ContactRelationship,
)
from autoapply_agent.schemas.validators import (
    MAX_TAGS,
    clean_text,
    email_address,
    http_url,
    phone_number,
    tag_list,
    visible_text,
)
from autoapply_agent.services.application_stages import ApplicationStage
from autoapply_agent.services.contacts import (
    MAX_CONTACT_NOTES_CHARS,
    MAX_LINK_NOTE_CHARS,
    ContactLinkView,
    contact_tags,
)
from autoapply_agent.services.job_search import as_utc

_TAGS_DESCRIPTION = (
    f"Up to {MAX_TAGS} labels such as 'python' or 'warm-intro' (lower-cased; spaces become '-')."
)


class _ContactFields(BaseModel):
    """Validation shared by create and update."""

    model_config = ConfigDict(extra="forbid")

    @field_validator("title", "company", check_fields=False)
    @classmethod
    def _one_line(cls, value: str | None) -> str | None:
        return clean_text(value, multiline=False)

    @field_validator("notes", check_fields=False)
    @classmethod
    def _multi_line(cls, value: str | None) -> str | None:
        return clean_text(value, multiline=True)

    @field_validator("email", check_fields=False)
    @classmethod
    def _email(cls, value: str | None) -> str | None:
        return email_address(value)

    @field_validator("phone", check_fields=False)
    @classmethod
    def _phone(cls, value: str | None) -> str | None:
        return phone_number(value)

    @field_validator("profile_url", check_fields=False)
    @classmethod
    def _profile_url(cls, value: str | None) -> str | None:
        return http_url(value)

    @field_validator("tags", check_fields=False)
    @classmethod
    def _tags(cls, value: list[str] | None) -> list[str] | None:
        return tag_list(value)


class ContactCreate(_ContactFields):
    """Add a person to the contacts book (``POST /contacts``)."""

    name: str = Field(min_length=1, max_length=200, description="Full name.")
    title: str | None = Field(
        default=None, max_length=200, description="Role or job title, e.g. 'Technical Recruiter'."
    )
    company: str | None = Field(default=None, max_length=256, description="Where they work.")
    email: str | None = Field(default=None, max_length=254, description="E-mail address.")
    phone: str | None = Field(default=None, max_length=40, description="Phone number.")
    profile_url: str | None = Field(
        default=None,
        max_length=1024,
        description="Public profile or personal page (absolute http/https URL).",
    )
    notes: str | None = Field(
        default=None, max_length=MAX_CONTACT_NOTES_CHARS, description="Free-form notes."
    )
    tags: list[str] | None = Field(default=None, max_length=50, description=_TAGS_DESCRIPTION)

    @field_validator("name")
    @classmethod
    def _name(cls, value: str) -> str:
        return visible_text(value)

    def values(self) -> dict[str, Any]:
        """Validated fields for :func:`~autoapply_agent.services.contacts.create_contact`."""

        return self.model_dump()


class ContactUpdate(_ContactFields):
    """Change a contact (``PATCH /contacts/{id}``): omitted fields are kept, ``null`` clears.

    ``name`` cannot be cleared.
    """

    name: str | None = Field(default=None, min_length=1, max_length=200)
    title: str | None = Field(default=None, max_length=200)
    company: str | None = Field(default=None, max_length=256)
    email: str | None = Field(default=None, max_length=254)
    phone: str | None = Field(default=None, max_length=40)
    profile_url: str | None = Field(default=None, max_length=1024)
    notes: str | None = Field(default=None, max_length=MAX_CONTACT_NOTES_CHARS)
    tags: list[str] | None = Field(default=None, max_length=50, description=_TAGS_DESCRIPTION)

    @field_validator("name")
    @classmethod
    def _name(cls, value: str | None) -> str:
        if value is None:
            raise PydanticCustomError("name_required", "name cannot be cleared")
        return visible_text(value)

    @model_validator(mode="after")
    def _has_a_field(self) -> ContactUpdate:
        if not self.model_fields_set:
            raise PydanticCustomError(
                "update_empty",
                "provide at least one of name, title, company, email, phone, profile_url, "
                "notes, tags",
            )
        return self

    def values(self) -> dict[str, Any]:
        """The sent fields only (``null`` clears)."""

        return self.model_dump(include=self.model_fields_set)


class ContactLinkRequest(BaseModel):
    """Link a contact to an application (``PUT /applications/{id}/contacts/{contact_id}``)."""

    model_config = ConfigDict(extra="forbid")

    relationship: ContactRelationship = Field(
        description="recruiter, hiring_manager, interviewer, referrer or other."
    )
    note: str | None = Field(
        default=None,
        max_length=MAX_LINK_NOTE_CHARS,
        description="How this person relates to this application (replaces any earlier note).",
    )

    @field_validator("note")
    @classmethod
    def _note(cls, value: str | None) -> str | None:
        return clean_text(value, multiline=False)


class ContactSummary(BaseModel):
    """A contact's identity and ways to reach them (no notes)."""

    id: int
    name: str
    title: str | None
    company: str | None
    email: str | None
    phone: str | None
    profile_url: str | None
    tags: list[str]

    @classmethod
    def from_contact(cls, contact: Contact) -> ContactSummary:
        """Summarize a persisted contact."""

        return cls(
            id=contact.id,
            name=contact.name,
            title=contact.title,
            company=contact.company,
            email=contact.email,
            phone=contact.phone,
            profile_url=contact.profile_url,
            tags=contact_tags(contact),
        )


class ContactApplicationRead(BaseModel):
    """One application a contact is linked to."""

    application_id: int
    relationship: ContactRelationship
    note: str | None
    linked_at: datetime
    stage: ApplicationStage
    archived: bool
    job_id: int
    job_title: str
    company: str | None

    @classmethod
    def from_view(cls, view: ContactLinkView) -> ContactApplicationRead:
        """Build the view of one link."""

        return cls(
            application_id=view.application.id,
            relationship=ContactRelationship(view.link.relationship),
            note=view.link.note,
            linked_at=as_utc(view.link.created_at),
            stage=ApplicationStage(view.application.stage),
            archived=view.application.archived,
            job_id=view.job.id,
            job_title=view.job.title,
            company=view.job.company,
        )


class ContactRead(ContactSummary):
    """A contact with notes, linked applications and the interviews they are on."""

    notes: str | None
    created_at: datetime
    updated_at: datetime
    applications: list[ContactApplicationRead] = Field(
        description="Applications this contact is linked to, oldest link first."
    )
    interview_ids: list[int] = Field(description="Interviews this contact is an interviewer on.")

    @classmethod
    def from_records(
        cls, contact: Contact, links: list[ContactLinkView], interview_ids: list[int]
    ) -> ContactRead:
        """Build the API view of a contact."""

        return cls(
            **ContactSummary.from_contact(contact).model_dump(),
            notes=contact.notes,
            created_at=as_utc(contact.created_at),
            updated_at=as_utc(contact.updated_at),
            applications=[ContactApplicationRead.from_view(view) for view in links],
            interview_ids=interview_ids,
        )


class ApplicationContactRead(BaseModel):
    """A contact linked to an application, with the link's relationship and note."""

    application_id: int
    contact_id: int
    relationship: ContactRelationship
    note: str | None
    linked_at: datetime
    updated_at: datetime
    contact: ContactSummary

    @classmethod
    def from_records(cls, link: ApplicationContact, contact: Contact) -> ApplicationContactRead:
        """Build the API view of a link."""

        return cls(
            application_id=link.application_id,
            contact_id=link.contact_id,
            relationship=ContactRelationship(link.relationship),
            note=link.note,
            linked_at=as_utc(link.created_at),
            updated_at=as_utc(link.updated_at),
            contact=ContactSummary.from_contact(contact),
        )
