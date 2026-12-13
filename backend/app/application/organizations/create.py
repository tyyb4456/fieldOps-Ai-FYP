"""The only way to create an organization in the MVP (Doc 04 §12)."""

from dataclasses import dataclass
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from app.application.context import ActorContext
from app.application.ports import UnitOfWorkFactory
from app.common.exceptions import DuplicateResourceError, InvalidInputError
from app.common.types import ActionSource, ActorType
from app.domain.organizations.enums import Role
from app.domain.organizations.rules import looks_like_email, normalize_email


@dataclass(frozen=True, slots=True, kw_only=True)
class CreatedOrganization:
    organization_id: UUID
    invitation_id: UUID


class CreateOrganization:
    """Creates the organization, its first admin, and their invitation in one transaction.

    For the platform operator only: it needs access to the server, and no API route or
    agent tool may call it. That is why it takes no actor. Sending the invitation is a
    separate step (``SendInvitation``), because Clerk is never called in a transaction.
    """

    def __init__(self, open_unit_of_work: UnitOfWorkFactory) -> None:
        self._open_unit_of_work = open_unit_of_work

    def execute(
        self, *, name: str, admin_email: str, admin_name: str, time_zone: str = "UTC"
    ) -> CreatedOrganization:
        name, admin_name = name.strip(), admin_name.strip()
        email = normalize_email(admin_email)
        if not name or not admin_name:
            raise InvalidInputError("The organization and the admin both need a name.")
        if not looks_like_email(email):
            raise InvalidInputError("The admin email is not valid.")
        try:
            ZoneInfo(time_zone)
        except (ValueError, OSError, KeyError):
            raise InvalidInputError("The time zone is not known. Example: Asia/Karachi.") from None

        organization_id = uuid4()
        operator = ActorContext(
            actor_type=ActorType.SYSTEM,
            organization_id=organization_id,
            source=ActionSource.COMMAND,
        )
        with self._open_unit_of_work(operator) as uow:
            if uow.organization_setup.name_is_taken(name):
                # Most likely the command was run twice.
                raise DuplicateResourceError("An organization with this name already exists.")
            uow.organization_setup.create_organization(name=name, time_zone=time_zone)
            invitation_id = uow.organization_setup.add_first_admin(
                email=email, display_name=admin_name
            )
            uow.audit.record(
                action="organization.created",
                resource_type="organization",
                resource_id=organization_id,
            )
            uow.audit.record(
                action="invitation.created",
                resource_type="user_invitation",
                resource_id=invitation_id,
                changes={"role": Role.ADMIN},
            )
            uow.commit()
        return CreatedOrganization(organization_id=organization_id, invitation_id=invitation_id)
