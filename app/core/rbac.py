from __future__ import annotations

import enum
from dataclasses import dataclass
from typing import Iterable

from fastapi import Depends, HTTPException, status

from app.models.models import RoleEnum, User


class Permission(str, enum.Enum):
    ITEMS_READ = "items:read"
    ITEMS_WRITE = "items:write"
    USERS_READ = "users:read"
    DOCUMENTS_READ = "documents:read"
    DOCUMENTS_CREATE = "documents:create"
    DOCUMENTS_WRITE = "documents:write"
    DOCUMENTS_POST = "documents:post"
    DOCUMENTS_VOID = "documents:void"
    EVENTS_READ = "events:read"
    REPORTS_READ = "reports:read"


ALL_PERMISSIONS = {perm.value for perm in Permission}

ROLE_PERMISSION_MAP: dict[RoleEnum, set[str]] = {
    RoleEnum.ADMIN: {"*"},
    RoleEnum.USER: {
        Permission.ITEMS_READ.value,
        Permission.USERS_READ.value,
        Permission.DOCUMENTS_READ.value,
        Permission.EVENTS_READ.value,
    },
}


GROUP_BUNDLE_MAP: dict[str, set[str]] = {
    "admin": {"*"},
    "operator": {
        Permission.ITEMS_READ.value,
        Permission.USERS_READ.value,
        Permission.DOCUMENTS_READ.value,
        Permission.DOCUMENTS_CREATE.value,
        Permission.DOCUMENTS_WRITE.value,
        Permission.DOCUMENTS_POST.value,
        Permission.EVENTS_READ.value,
    },
    "inventory_manager": {
        Permission.ITEMS_READ.value,
        Permission.ITEMS_WRITE.value,
        Permission.USERS_READ.value,
        Permission.DOCUMENTS_READ.value,
        Permission.DOCUMENTS_CREATE.value,
        Permission.DOCUMENTS_WRITE.value,
        Permission.DOCUMENTS_POST.value,
        Permission.DOCUMENTS_VOID.value,
        Permission.EVENTS_READ.value,
        Permission.REPORTS_READ.value,
    },
    "auditor": {
        Permission.ITEMS_READ.value,
        Permission.DOCUMENTS_READ.value,
        Permission.EVENTS_READ.value,
        Permission.REPORTS_READ.value,
    },
}


@dataclass
class Principal:
    user: User
    permissions: set[str]
    provider: str
    subject: str
    groups: set[str]

    def has_permission(self, permission: str) -> bool:
        return "*" in self.permissions or permission in self.permissions


def normalize_permission_values(values: Iterable[str]) -> set[str]:
    normalized = set()
    for value in values:
        if not value:
            continue
        v = value.strip()
        if not v:
            continue
        if v == "*" or v in ALL_PERMISSIONS:
            normalized.add(v)
    return normalized


def build_permissions(
    role: RoleEnum,
    explicit_permissions: Iterable[str] | None = None,
    bundles: Iterable[str] | None = None,
) -> set[str]:
    permissions = set(ROLE_PERMISSION_MAP.get(role, set()))
    if bundles:
        for bundle in bundles:
            permissions.update(GROUP_BUNDLE_MAP.get(bundle, set()))
    if explicit_permissions:
        permissions.update(normalize_permission_values(explicit_permissions))
    return permissions


def require_permissions(*required: Permission):
    required_values = [perm.value for perm in required]

    from app.core.auth import get_current_principal

    def checker(principal: Principal = Depends(get_current_principal)):
        missing = [value for value in required_values if not principal.has_permission(value)]
        if missing:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={
                    "code": "FORBIDDEN",
                    "message": f"Missing required permissions: {', '.join(missing)}",
                    "details": {"required": required_values},
                },
            )
        return principal

    return checker
