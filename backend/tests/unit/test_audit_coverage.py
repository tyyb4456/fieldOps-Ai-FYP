"""Nobody can forget the audit entry: every use case that saves something writes one, or says here
why it does not (Doc 11 §6, ADR 0016).

It reads the code of a use case and of everything in ``app.application`` that it calls. So it sees
that an entry is written somewhere on the way, and not that it is written in every case. The tests
of the use cases look at the entries themselves.
"""

import ast
import inspect
import textwrap
from collections.abc import Iterator
from types import FunctionType
from typing import Any

import pytest

from tests.unit.test_authorization_guards import USE_CASES

_CARD = "a card in the chat; nothing happens before the click, which has an entry"

# What is not in the audit, and why. Everything here is about the state of our own work or about
# what one person has seen, and no decision about a complaint, a job, a person or a document.
WITHOUT_ENTRY = {
    "AnswerMessage": "the answer in the chat; what its tools do has its own entries",
    "CancelRun": "stops an answer in the chat; the answer itself says so",
    "DeleteOldNotifications": "the regular deletion, of all organizations; it is in the log",
    "DeleteOldRunEvents": "the pieces of old answers; the answers themselves stay",
    "DeleteRejectedDocuments": "the refusal has an entry, and with it the file goes",
    "EndWorkflowRun": "follows a change of the complaint, which has an entry",
    "InterruptLostRuns": "ends answers whose process has died; the answer itself says so",
    "MarkAllNotificationsRead": "only what one person has seen",
    "MarkNotificationRead": "only what one person has seen",
    "PrepareAnswer": _CARD,
    "PrepareAssignmentDecision": _CARD,
    "PrepareBlocker": _CARD,
    "PrepareCancellation": _CARD,
    "PrepareCompletion": _CARD,
    "PrepareComplaintChange": _CARD,
    "PrepareFiles": _CARD,
    "PrepareRelease": _CARD,
    "PrepareReopening": _CARD,
    "PrepareReport": _CARD,
    "PrepareReportAnswer": _CARD,
    "PrepareReviewDecision": _CARD,
    "RefusePreparedAction": "nothing has happened, and the card itself says so",
    "RenameConversation": "the title that one person sees for their own chat",
    "ResolveConversation": "an empty chat; what is done in it has its own entries",
    "ResumeDocumentChecks": "asks for a check again; the result has an entry",
    "ResumeEmails": "tries an email again; the email has its own status",
    "ResumeFileChecks": "asks for a check again; the result has an entry",
    "ResumeImports": "asks for an import again; the result has an entry",
    "ResumeInvitations": "asks for an invitation again; the result has an entry",
    "RetryRun": "asks for an answer again; what its tools do has its own entries",
    "RevokeAtProvider": "the admin's revoking has an entry; this tells Clerk about it",
    "SendEmail": "the email has its own status, and an admin's second try has an entry",
    "SendMessage": "the message itself is the record",
    "SendReminders": "the notification itself is the record",
    "StartWorkflowRun": "follows a change of the complaint, which has an entry",
    "SwitchEmails": "a setting of one person for themself",
}


def _functions(value: object) -> Iterator[FunctionType]:
    if isinstance(value, FunctionType):
        yield value
    elif inspect.isclass(value):
        for base in value.__mro__:
            if base.__module__.startswith("app.application"):
                for member in vars(base).values():
                    found = getattr(member, "__func__", member)
                    if isinstance(found, FunctionType) and found.__module__ == base.__module__:
                        yield found


class _WithoutTypes(ast.NodeTransformer):
    """A class that is only the type of an argument is not called."""

    def visit_arg(self, node: ast.arg) -> ast.arg:
        node.annotation = None
        return node

    def visit_FunctionDef(self, node: ast.FunctionDef) -> ast.AST:
        node.returns = None
        return self.generic_visit(node)

    def visit_AnnAssign(self, node: ast.AnnAssign) -> ast.AST | None:
        return None if node.value is None else self.visit(node.value)


def _used(tree: ast.AST, function: FunctionType) -> Iterator[FunctionType]:
    """The functions of ours that this one names. Of ``Class.name`` only this one, so that
    ``Class.required_permission`` does not count as using the class."""
    parts = {
        id(node.value): node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute)
    }
    for node in ast.walk(tree):
        if not isinstance(node, ast.Name):
            continue
        value = function.__globals__.get(node.id)
        if not getattr(value, "__module__", "").startswith("app.application"):
            continue
        only = parts.get(id(node)) if inspect.isclass(value) else None
        yield from (one for one in _functions(value) if only in (None, one.__name__))


def _calls(use_case: type[Any]) -> set[str]:
    """Such as "uow.audit.record", also in the functions that it calls."""
    found: set[str] = set()
    seen: set[FunctionType] = set()
    waiting = list(_functions(use_case))
    while waiting:
        function = waiting.pop()
        if function in seen or function.__name__ == "__init__":
            continue
        seen.add(function)
        try:
            tree = _WithoutTypes().visit(ast.parse(textwrap.dedent(inspect.getsource(function))))
        except (OSError, TypeError):
            continue  # Written by dataclass.
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                found.add(ast.unparse(node.func))
        waiting.extend(_used(tree, function))
    return found


def _saves(calls: set[str]) -> bool:
    return any(call.endswith(".commit") for call in calls)


def _writes_an_entry(calls: set[str]) -> bool:
    return any(call.endswith("audit.record") for call in calls)


CALLS = {name: _calls(use_case) for name, use_case in USE_CASES.items()}
SAVING = sorted(name for name, calls in CALLS.items() if _saves(calls))


def test_the_list_is_not_empty() -> None:
    assert len(SAVING) > 60
    assert "GetComplaint" not in SAVING


@pytest.mark.parametrize("name", SAVING)
def test_every_use_case_that_saves_writes_an_entry(name: str) -> None:
    assert _writes_an_entry(CALLS[name]) != (name in WITHOUT_ENTRY)


def test_the_exceptions_are_still_needed() -> None:
    assert set(WITHOUT_ENTRY) <= set(SAVING)
