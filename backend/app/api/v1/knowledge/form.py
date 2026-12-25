"""The form of a document. It is read only after the person was checked.

The framework reads a form before it looks who is calling. For a file of 50 MB that is too late,
so these routes read it themselves, in a dependency that needs the person first.
"""

from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from typing import Annotated, Any

from fastapi import Depends, Request
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, ValidationError
from starlette.datastructures import UploadFile

from app.api.dependencies.context import CurrentActor
from app.api.v1.knowledge.schemas import DocumentDetails, VersionDetails
from app.application.context import ActorContext
from app.application.permissions import Permission

FILE = "file"
DETAILS = "details"
# Of the details. A title, a few names, and 50 models need much less.
_MAX_DETAILS = 64 * 1024


def _manager(actor: CurrentActor) -> ActorContext:
    actor.require(Permission.KNOWLEDGE_MANAGE)
    return actor


Manager = Annotated[ActorContext, Depends(_manager)]


@dataclass(frozen=True, slots=True)
class DocumentForm[Details: BaseModel]:
    actor: ActorContext
    details: Details
    file: UploadFile


def _problem(field: str, kind: str, message: str) -> dict[str, Any]:
    return {"type": kind, "loc": ("body", field), "msg": message, "input": None}


def _reader[Details: BaseModel](
    model: type[Details],
) -> Callable[..., AsyncIterator[DocumentForm[Details]]]:
    async def read_form(request: Request, actor: Manager) -> AsyncIterator[DocumentForm[Details]]:
        async with request.form(max_files=1, max_fields=1, max_part_size=_MAX_DETAILS) as form:
            problems = [
                _problem(name, "extra_forbidden", "Extra inputs are not permitted")
                for name in form
                if name not in (FILE, DETAILS)
            ]
            file, text = form.get(FILE), form.get(DETAILS)
            if not isinstance(file, UploadFile):
                problems.append(_problem(FILE, "missing", "Field required"))
            if not isinstance(text, str):
                problems.append(_problem(DETAILS, "missing", "Field required"))
            if problems or not isinstance(file, UploadFile) or not isinstance(text, str):
                raise RequestValidationError(problems)
            try:
                details = model.model_validate_json(text)
            except ValidationError as error:
                raise RequestValidationError(
                    [{**one, "loc": ("body", *one["loc"])} for one in error.errors()]
                ) from None
            yield DocumentForm(actor, details, file)

    return read_form


NewDocumentForm = Annotated[DocumentForm[DocumentDetails], Depends(_reader(DocumentDetails))]
NewVersionForm = Annotated[DocumentForm[VersionDetails], Depends(_reader(VersionDetails))]


def form_body(model: type[BaseModel]) -> dict[str, Any]:
    """For the OpenAPI document, which cannot see a form that the framework does not read."""
    details = model.model_json_schema(ref_template="#/components/schemas/{model}")
    # They are in the document already, because the answers have them too.
    details.pop("$defs", None)
    return {
        "requestBody": {
            "required": True,
            "content": {
                "multipart/form-data": {
                    "schema": {
                        "type": "object",
                        "required": [DETAILS, FILE],
                        "properties": {
                            DETAILS: details,
                            FILE: {
                                "type": "string",
                                "format": "binary",
                                "description": "A PDF of at most 50 MB.",
                            },
                        },
                    },
                    "encoding": {DETAILS: {"contentType": "application/json"}},
                }
            },
        }
    }
