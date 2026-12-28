"""What technicians and admins do with the approved documents: search them and open them
(Doc 09 §14). Customers cannot, and get answers only through their assistant."""

from typing import ClassVar
from uuid import UUID

from app.application.context import ActorContext
from app.application.evidence.read import FileContent
from app.application.files import FileMissingError, FileStorage
from app.application.knowledge.originals import original_key
from app.application.knowledge.retrieval import (
    KnowledgeRetrieval,
    SearchRequest,
    SearchResult,
    SearchScope,
)
from app.application.permissions import Permission
from app.application.ports import UnitOfWorkFactory
from app.application.work_orders.read import GetWorkOrder
from app.common.exceptions import NotFoundError, PermissionDeniedError
from app.domain.evidence.rules import PDF, download_name
from app.domain.knowledge.documents import Audience, VersionStatus
from app.domain.organizations.enums import Role

_STAFF = frozenset({Role.TECHNICIAN, Role.ADMIN})
# Their file has passed every check.
_CHECKED = frozenset(
    {
        VersionStatus.CHECKED,
        VersionStatus.PUBLISHED,
        VersionStatus.SUPERSEDED,
        VersionStatus.REVOKED,
    }
)


def _require_staff(actor: ActorContext, permission: Permission) -> None:
    """Customers have the permission too, for their assistant."""
    actor.require(permission)
    if actor.roles.isdisjoint(_STAFF):
        raise PermissionDeniedError()


class SearchKnowledge:
    required_permission: ClassVar[Permission] = Permission.KNOWLEDGE_READ

    def __init__(self, open_unit_of_work: UnitOfWorkFactory, retrieval: KnowledgeRetrieval) -> None:
        self._open_unit_of_work = open_unit_of_work
        self._retrieval = retrieval

    def execute(
        self, actor: ActorContext, request: SearchRequest, *, work_order_id: UUID | None = None
    ) -> SearchResult:
        """``work_order_id``: a job that this person may see. Its equipment decides the order of
        the results."""
        _require_staff(actor, self.required_permission)
        asset = None
        if work_order_id is not None:
            job = GetWorkOrder(self._open_unit_of_work).execute(actor, work_order_id)
            asset = job.complaint.asset
        return self._retrieval.search(
            SearchScope(
                organization_id=actor.organization_id,
                audience=Audience.TECHNICAL,
                work_order_id=work_order_id,
                asset_manufacturer=None if asset is None else asset.manufacturer,
                asset_model=None if asset is None else asset.model,
                stage="screen",
                asked_by=actor.user_id,
            ),
            request,
        )


class OpenDocument:
    """The document as a person reads it: the copy without scripts and attachments."""

    required_permission: ClassVar[Permission] = Permission.KNOWLEDGE_READ

    def __init__(self, open_unit_of_work: UnitOfWorkFactory, storage: FileStorage) -> None:
        self._open_unit_of_work = open_unit_of_work
        self._storage = storage

    def execute(self, actor: ActorContext, document_id: UUID, version_id: UUID) -> FileContent:
        _require_staff(actor, self.required_permission)
        with self._open_unit_of_work(actor) as uow:
            versions = uow.knowledge.get(document_id).versions
        version = next((one for one in versions if one.id == version_id), None)
        allowed = (
            _CHECKED
            if Permission.KNOWLEDGE_MANAGE in actor.permissions
            # Nobody should repair something with a manual that does not count any more.
            else frozenset({VersionStatus.PUBLISHED})
        )
        if version is None or version.status not in allowed or version.file_deleted_at is not None:
            raise NotFoundError()
        try:
            content = self._storage.read(original_key(version.storage_key))
        except FileMissingError:
            raise NotFoundError("This document cannot be shown in the app.") from None
        return FileContent(
            content=content,
            content_type=PDF.content_type,
            file_name=download_name(version.file_name, PDF),
        )
