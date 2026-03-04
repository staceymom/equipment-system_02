from __future__ import annotations

import os
import threading
import time
from typing import Any

import requests
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jose import JWTError, jwt
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.rbac import Principal, build_permissions
from app.core.security import ALGORITHM, SECRET_KEY
from app.db.database import get_db
from app.models.models import RoleEnum, User

bearer_scheme = HTTPBearer(auto_error=False)


def _split_csv(value: str) -> set[str]:
    return {part.strip() for part in value.split(",") if part.strip()}


class _OIDCCache:
    def __init__(self):
        self._lock = threading.Lock()
        self._metadata: dict[str, Any] | None = None
        self._metadata_expiry = 0.0
        self._jwks: dict[str, Any] | None = None
        self._jwks_expiry = 0.0

    def get_metadata(self, metadata_url: str, ttl_sec: int) -> dict[str, Any]:
        now = time.time()
        with self._lock:
            if self._metadata and now < self._metadata_expiry:
                return self._metadata
        resp = requests.get(metadata_url, timeout=5)
        resp.raise_for_status()
        data = resp.json()
        with self._lock:
            self._metadata = data
            self._metadata_expiry = now + ttl_sec
        return data

    def get_jwks(self, jwks_url: str, ttl_sec: int) -> dict[str, Any]:
        now = time.time()
        with self._lock:
            if self._jwks and now < self._jwks_expiry:
                return self._jwks
        resp = requests.get(jwks_url, timeout=5)
        resp.raise_for_status()
        data = resp.json()
        with self._lock:
            self._jwks = data
            self._jwks_expiry = now + ttl_sec
        return data

    def invalidate_jwks(self):
        with self._lock:
            self._jwks = None
            self._jwks_expiry = 0.0


_oidc_cache = _OIDCCache()


def _unauthorized(message: str):
    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail={"code": "UNAUTHORIZED", "message": message, "details": None},
        headers={"WWW-Authenticate": "Bearer"},
    )


def _resolve_oidc_settings() -> dict[str, Any]:
    issuer = os.getenv("OIDC_ISSUER", "").strip().rstrip("/")
    if not issuer:
        return {"enabled": False}

    metadata_url = os.getenv("OIDC_METADATA_URL", "").strip()
    if not metadata_url:
        metadata_url = f"{issuer}/.well-known/openid-configuration"

    audience = os.getenv("OIDC_AUDIENCE", "").strip() or None
    algorithms = [alg.strip() for alg in os.getenv("OIDC_ALGORITHMS", "RS256").split(",") if alg.strip()]
    return {
        "enabled": True,
        "issuer": issuer,
        "metadata_url": metadata_url,
        "audience": audience,
        "algorithms": algorithms,
        "cache_ttl_sec": int(os.getenv("OIDC_CACHE_TTL_SEC", "600")),
        "username_claim": os.getenv("OIDC_USERNAME_CLAIM", "preferred_username"),
        "name_claim": os.getenv("OIDC_NAME_CLAIM", "name"),
        "groups_claim": os.getenv("OIDC_GROUPS_CLAIM", "groups"),
        "permissions_claim": os.getenv("OIDC_PERMISSIONS_CLAIM", "permissions"),
        "roles_claim": os.getenv("OIDC_ROLES_CLAIM", "roles"),
        "admin_groups": _split_csv(os.getenv("OIDC_ADMIN_GROUPS", "")),
        "operator_groups": _split_csv(os.getenv("OIDC_OPERATOR_GROUPS", "")),
        "inventory_manager_groups": _split_csv(os.getenv("OIDC_INVENTORY_MANAGER_GROUPS", "")),
        "auditor_groups": _split_csv(os.getenv("OIDC_AUDITOR_GROUPS", "")),
    }


def _resolve_saml_header_settings() -> dict[str, Any]:
    enabled = os.getenv("SAML_HEADER_AUTH_ENABLED", "false").strip().lower() in {"1", "true", "yes", "on"}
    return {
        "enabled": enabled,
        "provider_name": "saml-header",
        "secret": os.getenv("SAML_PROXY_SHARED_SECRET", "").strip(),
        "secret_header": os.getenv("SAML_PROXY_SECRET_HEADER", "x-sso-proxy-secret").lower(),
        "user_header": os.getenv("SAML_USER_HEADER", "x-sso-user").lower(),
        "name_header": os.getenv("SAML_NAME_HEADER", "x-sso-name").lower(),
        "groups_header": os.getenv("SAML_GROUPS_HEADER", "x-sso-groups").lower(),
        "admin_groups": _split_csv(os.getenv("SAML_ADMIN_GROUPS", "")),
        "operator_groups": _split_csv(os.getenv("SAML_OPERATOR_GROUPS", "")),
        "inventory_manager_groups": _split_csv(os.getenv("SAML_INVENTORY_MANAGER_GROUPS", "")),
        "auditor_groups": _split_csv(os.getenv("SAML_AUDITOR_GROUPS", "")),
    }


def _build_bundle_names(groups: set[str], settings: dict[str, Any]) -> set[str]:
    bundles = set()
    if groups & settings.get("admin_groups", set()):
        bundles.add("admin")
    if groups & settings.get("operator_groups", set()):
        bundles.add("operator")
    if groups & settings.get("inventory_manager_groups", set()):
        bundles.add("inventory_manager")
    if groups & settings.get("auditor_groups", set()):
        bundles.add("auditor")
    return bundles


def _extract_scope_permissions(claims: dict[str, Any]) -> set[str]:
    permissions = set()
    raw_permissions = claims.get("permissions")
    if isinstance(raw_permissions, list):
        permissions.update(str(value) for value in raw_permissions)

    raw_scope = claims.get("scp")
    if isinstance(raw_scope, str):
        permissions.update(part.strip() for part in raw_scope.split(" ") if part.strip())
    return permissions


def _normalize_claim_values(raw: Any) -> set[str]:
    if isinstance(raw, list):
        return {str(value).strip() for value in raw if str(value).strip()}
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            return set()
        delimiter = "," if "," in text else " "
        return {part.strip() for part in text.split(delimiter) if part.strip()}
    return set()


def _identity_role_strict_sync_enabled() -> bool:
    return os.getenv("IDENTITY_ROLE_STRICT_SYNC", "true").strip().lower() in {"1", "true", "yes", "on"}


def _is_group_overage(claims: dict[str, Any], groups_claim: str) -> bool:
    if bool(claims.get("hasgroups")):
        return True
    claim_names = claims.get("_claim_names")
    if isinstance(claim_names, dict):
        pointed = claim_names.get(groups_claim) or claim_names.get("groups")
        if pointed:
            return True
    return False


def _upsert_identity_user(db: Session, employee_code: str, name: str, role: RoleEnum) -> User:
    normalized_code = employee_code.strip().upper()
    if not normalized_code:
        _unauthorized("Invalid identity without employee code")

    user = db.query(User).filter(User.employee_code == normalized_code).first()
    if user:
        user.name = name or user.name or normalized_code
        user.is_active = True
        if _identity_role_strict_sync_enabled():
            user.role = role
        elif user.role != RoleEnum.ADMIN and role == RoleEnum.ADMIN:
            user.role = RoleEnum.ADMIN
        db.flush()
        return user

    new_user = User(
        employee_code=normalized_code,
        name=name or normalized_code,
        role=role,
        is_active=True,
    )
    db.add(new_user)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        user = db.query(User).filter(User.employee_code == normalized_code).first()
        if not user:
            raise
        return user
    return new_user


def _resolve_local_principal(token: str, db: Session) -> Principal | None:
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        user_id_raw: Any = payload.get("sub")
        user_id = int(user_id_raw)
    except (JWTError, TypeError, ValueError):
        return None

    user = db.query(User).filter(User.id == user_id, User.is_active.is_(True)).first()
    if not user:
        _unauthorized("Local user not found or inactive")

    explicit_permissions = payload.get("permissions") or []
    permissions = build_permissions(user.role, explicit_permissions=explicit_permissions)
    return Principal(
        user=user,
        permissions=permissions,
        provider="local",
        subject=str(user.id),
        groups=set(),
    )


def _resolve_oidc_principal(token: str, db: Session) -> Principal | None:
    settings = _resolve_oidc_settings()
    if not settings["enabled"]:
        return None

    try:
        unverified_header = jwt.get_unverified_header(token)
        kid = unverified_header.get("kid")
    except JWTError:
        return None

    metadata = _oidc_cache.get_metadata(settings["metadata_url"], settings["cache_ttl_sec"])
    jwks_url = metadata.get("jwks_uri") or os.getenv("OIDC_JWKS_URL", "").strip()
    if not jwks_url:
        _unauthorized("OIDC metadata does not contain jwks_uri")

    jwks = _oidc_cache.get_jwks(jwks_url, settings["cache_ttl_sec"])
    keys = jwks.get("keys", [])
    key = next((candidate for candidate in keys if candidate.get("kid") == kid), None)
    if not key:
        _oidc_cache.invalidate_jwks()
        jwks = _oidc_cache.get_jwks(jwks_url, settings["cache_ttl_sec"])
        keys = jwks.get("keys", [])
        key = next((candidate for candidate in keys if candidate.get("kid") == kid), None)
    if not key:
        _unauthorized("OIDC signing key not found")

    decode_kwargs: dict[str, Any] = {
        "algorithms": settings["algorithms"],
        "issuer": settings["issuer"],
        "options": {"verify_aud": bool(settings["audience"])},
    }
    if settings["audience"]:
        decode_kwargs["audience"] = settings["audience"]

    try:
        claims = jwt.decode(token, key, **decode_kwargs)
    except JWTError:
        return None

    subject = str(claims.get("sub", "")).strip()
    if not subject:
        _unauthorized("OIDC token missing sub")

    employee_code = str(
        claims.get(settings["username_claim"])
        or claims.get("upn")
        or claims.get("email")
        or subject
    ).strip()
    display_name = str(claims.get(settings["name_claim"]) or employee_code).strip()

    groups_raw = claims.get(settings["groups_claim"], [])
    roles_raw = claims.get(settings["roles_claim"], [])
    groups = _normalize_claim_values(groups_raw)
    roles = _normalize_claim_values(roles_raw)
    groups.update(roles)

    if not groups and _is_group_overage(claims, settings["groups_claim"]):
        _unauthorized(
            "OIDC groups claim overage detected. Configure app roles/roles claim or provide group resolution strategy."
        )

    bundle_names = _build_bundle_names(groups, settings)

    role = RoleEnum.ADMIN if "admin" in bundle_names else RoleEnum.USER
    user = _upsert_identity_user(db, employee_code, display_name, role)

    explicit_permissions = _extract_scope_permissions(claims)
    permissions = build_permissions(user.role, explicit_permissions=explicit_permissions, bundles=bundle_names)
    return Principal(
        user=user,
        permissions=permissions,
        provider="oidc",
        subject=subject,
        groups=groups,
    )


def _resolve_saml_header_principal(request: Request, db: Session) -> Principal | None:
    settings = _resolve_saml_header_settings()
    if not settings["enabled"]:
        return None

    headers = {k.lower(): v for k, v in request.headers.items()}
    if settings["secret"]:
        if headers.get(settings["secret_header"]) != settings["secret"]:
            _unauthorized("Invalid SAML proxy secret")

    raw_user = headers.get(settings["user_header"], "").strip()
    if not raw_user:
        return None

    display_name = headers.get(settings["name_header"], "").strip() or raw_user
    groups_header = headers.get(settings["groups_header"], "")
    groups = {part.strip() for part in groups_header.replace(";", ",").split(",") if part.strip()}
    bundle_names = _build_bundle_names(groups, settings)
    role = RoleEnum.ADMIN if "admin" in bundle_names else RoleEnum.USER
    user = _upsert_identity_user(db, raw_user, display_name, role)

    permissions = build_permissions(user.role, bundles=bundle_names)
    return Principal(
        user=user,
        permissions=permissions,
        provider=settings["provider_name"],
        subject=raw_user,
        groups=groups,
    )


def get_current_principal(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    db: Session = Depends(get_db),
) -> Principal:
    principal: Principal | None = None

    if credentials is not None:
        if credentials.scheme.lower() != "bearer":
            _unauthorized("Unsupported authorization scheme")
        token = credentials.credentials
        principal = _resolve_local_principal(token, db)
        if principal is None:
            principal = _resolve_oidc_principal(token, db)
        if principal is None:
            _unauthorized("Invalid bearer token")
    else:
        principal = _resolve_saml_header_principal(request, db)
        if principal is None:
            _unauthorized("Missing authentication credentials")

    request.state.auth_provider = principal.provider
    request.state.auth_subject = principal.subject
    request.state.auth_user_id = principal.user.id
    request.state.auth_permissions = sorted(principal.permissions)
    return principal
