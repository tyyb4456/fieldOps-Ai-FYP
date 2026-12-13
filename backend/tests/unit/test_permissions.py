"""What each role may do. The table in Doc 04 §6 is the source."""

import re

import pytest

from app.application.permissions import (
    ROLE_PERMISSIONS,
    SYSTEM_ONLY_PERMISSIONS,
    Permission,
    permissions_for,
)
from app.domain.organizations.enums import Role
from tests.unit.test_architecture import DOCS


def test_roles_match_the_table_in_doc_04() -> None:
    text = (DOCS / "04_authentication_and_authorization.md").read_text(encoding="utf-8")
    rows = re.findall(
        r"^\| `([a-z_]+:[a-z_]+)` \| (yes|) ?\| (yes|) ?\| (yes|) ?\|$", text, flags=re.MULTILINE
    )
    documented = {
        Permission(name): {
            role
            for role, cell in zip((Role.CUSTOMER, Role.TECHNICIAN, Role.ADMIN), cells, strict=True)
            if cell
        }
        for name, *cells in rows
    }

    assert documented == {
        permission: {role for role in Role if permission in ROLE_PERMISSIONS[role]}
        for permission in Permission
    }


def test_every_permission_belongs_to_someone() -> None:
    assert permissions_for(Role) | SYSTEM_ONLY_PERMISSIONS == set(Permission)
    assert not permissions_for(Role) & SYSTEM_ONLY_PERMISSIONS


@pytest.mark.parametrize("role", [Role.CUSTOMER, Role.TECHNICIAN])
def test_only_admins_decide_and_manage(role: Role) -> None:
    admin_only = {
        Permission.USER_MANAGE,
        Permission.SETUP_READ,
        Permission.SETUP_MANAGE,
        Permission.COMPLAINT_READ_ALL,
        Permission.WORK_ORDER_READ_ALL,
        Permission.COMPLAINT_APPROVE,
        Permission.COMPLAINT_UPDATE,
        Permission.ASSIGNMENT_APPROVE,
        Permission.REPORT_REVIEW,
        Permission.KNOWLEDGE_MANAGE,
    }

    assert not ROLE_PERMISSIONS[role] & admin_only


def test_roles_combine_and_no_role_gives_nothing() -> None:
    both = permissions_for([Role.TECHNICIAN, Role.CUSTOMER])

    assert both == ROLE_PERMISSIONS[Role.TECHNICIAN] | ROLE_PERMISSIONS[Role.CUSTOMER]
    assert permissions_for([]) == frozenset()
