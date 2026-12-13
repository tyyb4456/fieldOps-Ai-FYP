"""Finding or adding the person behind a technician or a customer contact.

Organizations share the ``users`` table. An admin who adds an email address is not told
whether that person already has an account (Doc 11 §9.3), and never changes the name or phone
of someone who signs in or whom another organization knows.
"""

from app.application.ports import UnitOfWork
from app.application.setup.common import required_text, text
from app.application.setup.ports import SetupPerson
from app.common.exceptions import ConflictError, InvalidInputError
from app.domain.organizations.rules import looks_like_email, normalize_email

PERSON_DETAILS_KEPT = "person_details_kept"


def clean_email(email: str) -> str:
    email = normalize_email(email)
    if not looks_like_email(email):
        raise InvalidInputError("The email address is not valid.")
    return email


def find_or_add_person(uow: UnitOfWork, *, email: str, name: str, phone: str | None) -> SetupPerson:
    """No email is sent. Sending an invitation is a separate step (Doc 04 §5)."""
    name = required_text(name, "A name")
    return uow.people.find_by_email(email) or uow.people.add_invited(
        email=email, display_name=name, phone=text(phone)
    )


def update_person(
    uow: UnitOfWork, person: SetupPerson, *, email: str, name: str, phone: str | None
) -> tuple[bool, tuple[str, ...]]:
    """(did something change, warnings)."""
    if person.email != email:
        # The address decides who can sign in, so it is never swapped on a record.
        raise ConflictError(
            "The email address of an existing person cannot be changed.",
            code="EMAIL_CANNOT_CHANGE",
        )
    name, phone = required_text(name, "A name"), text(phone)
    if (person.display_name, person.phone) == (name, phone):
        return False, ()
    if not uow.people.may_be_edited(person.user_id):
        return False, (PERSON_DETAILS_KEPT,)
    uow.people.update(person.user_id, display_name=name, phone=phone)
    uow.audit.record(
        action="user.details_changed",
        resource_type="user",
        resource_id=person.user_id,
        changes={
            "fields": [
                field
                for field, old, new in (
                    ("display_name", person.display_name, name),
                    ("phone", person.phone, phone),
                )
                if old != new
            ]
        },
    )
    return True, ()
