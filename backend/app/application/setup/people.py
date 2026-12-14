"""Finding or adding the person behind a technician or a customer contact.

Organizations share the ``users`` table. An admin who adds an email address is not told
whether that person already has an account (Doc 11 §9.3), and never changes the name or phone
of someone who signs in or whom another organization knows.
"""

from app.application.ports import UnitOfWork
from app.application.setup.common import KEEP, Given, required_text, text
from app.application.setup.ports import SetupPerson
from app.common.exceptions import ConflictError, InvalidInputError
from app.domain.organizations.rules import looks_like_email, normalize_email
from app.domain.setup.rules import MAX_EMAIL, MAX_NAME, MAX_PHONE

PERSON_DETAILS_KEPT = "person_details_kept"


def clean_email(value: str | None, field: str = "email") -> str:
    email = normalize_email(required_text(value, "An email address", field, MAX_EMAIL))
    if not looks_like_email(email):
        raise InvalidInputError("The email address is not valid.", details={"field": field})
    return email


def _name(value: str | None) -> str:
    return required_text(value, "A name", "name", MAX_NAME)


def _phone(value: str | None) -> str | None:
    return text(value, "phone", MAX_PHONE)


def find_or_add_person(
    uow: UnitOfWork, *, email: str, name: Given[str | None], phone: Given[str | None]
) -> SetupPerson:
    """No email is sent. Sending an invitation is a separate step (Doc 04 §5).

    Somebody who is known already gets this name and phone too, if they may be edited. Otherwise
    saving the same values a second time would change them. Nobody is told about it, because that
    would say that this person has an account.
    """
    display_name = _name(None if name is KEEP else name)
    known = uow.people.find_by_email(email)
    if known is None:
        return uow.people.add_invited(
            email=email, display_name=display_name, phone=_phone(None if phone is KEEP else phone)
        )
    update_person(uow, known, email=KEEP, name=name, phone=phone)
    return known


def update_person(
    uow: UnitOfWork,
    person: SetupPerson,
    *,
    email: Given[str],
    name: Given[str | None],
    phone: Given[str | None],
) -> tuple[bool, tuple[str, ...]]:
    """(did something change, warnings)."""
    if email is not KEEP and person.email != email:
        # The address decides who can sign in, so it is never swapped on a record.
        raise ConflictError(
            "The email address of an existing person cannot be changed.",
            code="EMAIL_CANNOT_CHANGE",
            details={"field": "email"},
        )
    new_name = person.display_name if name is KEEP else _name(name)
    new_phone = person.phone if phone is KEEP else _phone(phone)
    if (person.display_name, person.phone) == (new_name, new_phone):
        return False, ()
    if not uow.people.may_be_edited(person.user_id):
        return False, (PERSON_DETAILS_KEPT,)
    uow.people.update(person.user_id, display_name=new_name, phone=new_phone)
    uow.audit.record(
        action="user.details_changed",
        resource_type="user",
        resource_id=person.user_id,
        changes={
            "fields": [
                field
                for field, old, new in (
                    ("display_name", person.display_name, new_name),
                    ("phone", person.phone, new_phone),
                )
                if old != new
            ]
        },
    )
    return True, ()
