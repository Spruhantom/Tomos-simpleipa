"""Authenticated management API with a fail-closed FreeIPA provider boundary."""
from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone
from typing import Protocol
from uuid import uuid4

import jwt
from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response
from pwdlib import PasswordHash
from pydantic import BaseModel, Field

from .api_types import (
    DirectoryError, DirectoryUnavailable, DuplicateEntry,
    GroupCreate, GroupRecord, UserCreate, UserRecord,
)
from .freeipa import FreeIPADirectory
from .dns_types import DNSRecord, DNSRecordCreate, DNSZoneCreate
from .certificate_types import CertificateRecord, CertificateRequest, CertificateRequestResult
from .audit import (actor_from_authorization, emit_api_event, emit_administrator_event,
                    list_audit_events, verify_audit_chain, new_request_id)
from .session_store import is_session_revoked, revoke_session
from .admin_store import create_account, list_accounts, load_accounts, update_account
from .login_protection import (clear_login_failures, is_rate_limited, record_login_failure)


password_hasher = PasswordHash.recommended()


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=128)
    password: str = Field(min_length=1, max_length=1024)


class AdministratorCreate(BaseModel):
    username: str = Field(min_length=1, max_length=128, pattern=r"^[a-zA-Z0-9._-]+$")
    password: str = Field(min_length=12, max_length=1024)
    role: str


class AdministratorUpdate(BaseModel):
    password: str | None = Field(default=None, min_length=12, max_length=1024)
    role: str | None = None
    enabled: bool | None = None


class DirectoryProvider(Protocol):
    def list_users(self) -> list[UserRecord]: ...
    def create_user(self, data: UserCreate) -> UserRecord: ...
    def list_groups(self) -> list[GroupRecord]: ...
    def create_group(self, data: GroupCreate) -> GroupRecord: ...
    def list_dns_zones(self): ...
    def create_dns_zone(self, name: str): ...
    def list_dns_records(self, zone: str, name: str = "@"): ...
    def create_dns_record(self, zone: str, data: DNSRecordCreate): ...
    def list_certificates(self) -> list[CertificateRecord]: ...
    def request_certificate(self, data: CertificateRequest) -> CertificateRequestResult: ...


class UnconfiguredDirectory:
    def _unavailable(self):
        raise DirectoryUnavailable("No FreeIPA directory provider is configured")

    def list_users(self):
        self._unavailable()

    def create_user(self, data):
        self._unavailable()

    def list_groups(self):
        self._unavailable()

    def create_group(self, data):
        self._unavailable()

    def list_dns_zones(self):
        self._unavailable()

    def create_dns_zone(self, name):
        self._unavailable()

    def list_dns_records(self, zone, name="@"):
        self._unavailable()

    def create_dns_record(self, zone, data):
        self._unavailable()

    def list_certificates(self):
        self._unavailable()

    def request_certificate(self, data):
        self._unavailable()


class MemoryDirectory:
    """In-memory provider for tests only; never selected in production."""

    def __init__(self):
        self.users: dict[str, UserRecord] = {}
        self.groups: dict[str, GroupRecord] = {}
        self.dns_zones: set[str] = set()
        self.dns_records: dict[tuple[str, str, str, str], DNSRecord] = {}
        self.certificates: dict[str, CertificateRecord] = {}

    def list_users(self):
        return list(self.users.values())

    def create_user(self, data: UserCreate):
        if data.username in {u.username for u in self.users.values()}:
            raise DuplicateEntry("A user with that username already exists")
        record = UserRecord(id=str(uuid4()), **data.model_dump())
        self.users[record.id] = record
        return record

    def list_groups(self):
        return list(self.groups.values())

    def create_group(self, data: GroupCreate):
        if data.name in {g.name for g in self.groups.values()}:
            raise DuplicateEntry("A group with that name already exists")
        record = GroupRecord(id=str(uuid4()), **data.model_dump())
        self.groups[record.id] = record
        return record

    def list_dns_zones(self):
        return [{"name": name} for name in sorted(self.dns_zones)]

    def create_dns_zone(self, name: str):
        if name in self.dns_zones:
            raise DuplicateEntry("That DNS zone already exists")
        self.dns_zones.add(name)
        return {"name": name}

    def list_dns_records(self, zone: str, name: str = "@"):
        if zone not in self.dns_zones:
            raise DirectoryUnavailable("DNS zone was not found")
        return [record for (z, n, _t, _v), record in self.dns_records.items() if z == zone and n == name]

    def create_dns_record(self, zone: str, data: DNSRecordCreate):
        if zone not in self.dns_zones:
            raise DirectoryUnavailable("DNS zone was not found")
        key = (zone, data.name, data.record_type, data.value)
        if key in self.dns_records:
            raise DuplicateEntry("That DNS record already exists")
        record = DNSRecord(name=data.name, record_type=data.record_type, value=data.value)
        self.dns_records[key] = record
        return record

    def list_certificates(self):
        return list(self.certificates.values())

    def request_certificate(self, data: CertificateRequest):
        # Test provider only: a stable fake serial makes API behaviour testable.
        serial = str(1001 + len(self.certificates))
        record = CertificateRecord(
            serial_number=serial, subject=f"CSR for {data.principal}",
            principal=data.principal, status="REQUESTED",
        )
        self.certificates[serial] = record
        return {"serial_number": serial, "request_id": None, "subject": record.subject, "certificate": None}


class Principal(BaseModel):
    subject: str
    role: str


ROLES = {"super_admin", "administrator", "dns_manager", "read_only"}
PERMISSIONS = {
    "super_admin": {"users.read", "users.write", "groups.read", "groups.write",
                    "dns.read", "dns.write", "certificates.read", "certificates.write", "admins.manage"},
    "administrator": {"users.read", "users.write", "groups.read", "groups.write",
                      "dns.read", "dns.write", "certificates.read", "certificates.write"},
    "dns_manager": {"dns.read", "dns.write"},
    "read_only": {"users.read", "groups.read", "dns.read", "certificates.read"},
}


def _jwt_settings() -> tuple[str, dict[str, dict[str, str]]]:
    """Load configured administrator identities; never accept roles from a token."""
    secret = os.getenv("SIMPLEIPA_JWT_SECRET", "")
    raw_accounts = os.getenv("SIMPLEIPA_ADMIN_ACCOUNTS", "")
    accounts: dict[str, dict[str, str]] = {}
    if raw_accounts:
        try:
            parsed = json.loads(raw_accounts)
        except json.JSONDecodeError as exc:
            raise HTTPException(status_code=503, detail="Administrator account configuration is invalid") from exc
        if not isinstance(parsed, dict):
            raise HTTPException(status_code=503, detail="Administrator account configuration is invalid")
        for username, account in parsed.items():
            if (
                not isinstance(username, str) or not username or len(username) > 128
                or not isinstance(account, dict)
                or not isinstance(account.get("password_hash"), str)
                or not account["password_hash"]
                or account.get("role") not in ROLES
            ):
                raise HTTPException(status_code=503, detail="Administrator account configuration is invalid")
            accounts[username] = {
                "password_hash": account["password_hash"],
                "role": account["role"],
            }
    else:
        # Backwards-compatible single-super-admin bootstrap.
        username = os.getenv("SIMPLEIPA_ADMIN_USERNAME", "")
        password_hash = os.getenv("SIMPLEIPA_ADMIN_PASSWORD_HASH", "")
        if username and password_hash:
            accounts[username] = {"password_hash": password_hash, "role": "super_admin"}

    if len(secret) < 32:
        raise HTTPException(status_code=503, detail="Administrator authentication is not configured securely")
    try:
        accounts = load_accounts(accounts)
    except (OSError, ValueError) as exc:
        raise HTTPException(status_code=503, detail="Administrator account store is unavailable") from exc
    if not accounts:
        raise HTTPException(status_code=503, detail="No enabled administrator accounts are configured")
    return secret, accounts


def require_principal(authorization: str | None = Header(default=None)) -> Principal:
    secret, accounts = _jwt_settings()
    scheme, _, token = (authorization or "").partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise HTTPException(status_code=401, detail="Bearer token required")
    try:
        claims = jwt.decode(
            token, secret, algorithms=["HS256"], issuer="simpleipa",
            audience="simpleipa-admin",
            options={"require": ["exp", "iat", "sub", "iss", "aud", "jti", "sv"]},
        )
    except jwt.PyJWTError as exc:
        raise HTTPException(status_code=401, detail="Invalid or expired session") from exc
    subject = claims.get("sub")
    jti = claims.get("jti")
    account = accounts.get(subject) if isinstance(subject, str) else None
    if account is None:
        raise HTTPException(status_code=401, detail="Administrator account is no longer configured")
    if not isinstance(jti, str) or is_session_revoked(jti):
        raise HTTPException(status_code=401, detail="Session has been revoked")
    if claims.get("sv") != account["session_version"]:
        raise HTTPException(status_code=401, detail="Session has been revoked")
    return Principal(subject=subject, role=account["role"])


def require_permission(permission: str):
    def dependency(principal: Principal = Depends(require_principal)) -> Principal:
        if permission not in PERMISSIONS[principal.role]:
            raise HTTPException(status_code=403, detail="Insufficient administrator permissions")
        return principal
    return dependency


def create_app(directory: DirectoryProvider | None = None) -> FastAPI:
    app = FastAPI(title="SimpleIPA Management API", version="0.3.0")
    if directory is not None:
        app.state.directory = directory
    elif os.getenv("SIMPLEIPA_FREEIPA_URL"):
        app.state.directory = FreeIPADirectory.from_environment()
    else:
        app.state.directory = UnconfiguredDirectory()

    def get_directory() -> DirectoryProvider:
        return app.state.directory

    @app.middleware("http")
    async def audit_api_requests(request, call_next):
        # Keep health probes out of the security audit stream.
        if not request.url.path.startswith("/api/v1/"):
            return await call_next(request)

        request_id = new_request_id()
        status_code = 500
        try:
            response = await call_next(request)
            status_code = response.status_code
            response.headers["X-Request-ID"] = request_id
            return response
        finally:
            # Use the registered route template, never a path containing user
            # supplied object names. No body, query string, cookie or token is logged.
            route = getattr(request.scope.get("route"), "path", "unmatched")
            emit_api_event(
                request_id=request_id,
                actor=actor_from_authorization(request.headers.get("authorization")),
                method=request.method,
                route=route,
                status_code=status_code,
            )

    def map_directory_error(error: DirectoryError):
        if isinstance(error, DirectoryUnavailable):
            raise HTTPException(status_code=503, detail=str(error)) from error
        if isinstance(error, DuplicateEntry):
            raise HTTPException(status_code=409, detail=str(error)) from error
        raise HTTPException(status_code=502, detail="Directory operation failed") from error

    @app.get("/health")
    def health():
        return {"status": "ok", "service": "simpleipa-api"}

    @app.post("/api/v1/auth/login")
    def login(data: LoginRequest, request: Request):
        secret, accounts = _jwt_settings()
        account = accounts.get(data.username)
        # Never trust X-Forwarded-For here: it is client-controlled unless a
        # separately configured, network-restricted proxy boundary is added.
        client_ip = request.client.host if request.client else "unknown"
        limited = is_rate_limited(data.username, client_ip)
        # Verify a real hash for unknown users too, reducing username timing leaks.
        verification_hash = account["password_hash"] if account else next(iter(accounts.values()))["password_hash"]
        password_valid = password_hasher.verify(data.password, verification_hash)
        if limited:
            # Do not extend an active cooldown on every rejected request; otherwise
            # repeated traffic could keep an account or shared IP locked forever.
            raise HTTPException(status_code=401, detail="Invalid username or password")
        if account is None or not password_valid:
            record_login_failure(data.username, client_ip)
            raise HTTPException(status_code=401, detail="Invalid username or password")
        clear_login_failures(data.username, client_ip)
        now = datetime.now(timezone.utc)
        token = jwt.encode(
            {"sub": data.username, "iss": "simpleipa", "aud": "simpleipa-admin",
             "jti": str(uuid4()), "sv": account["session_version"],
             "iat": now, "exp": now + timedelta(minutes=15)},
            secret, algorithm="HS256",
        )
        return {"access_token": token, "token_type": "bearer", "expires_in": 900}

    @app.get("/api/v1/admins")
    def get_administrators(_: Principal = Depends(require_permission("admins.manage"))):
        return list_accounts()

    @app.post("/api/v1/admins", status_code=201)
    def add_administrator(data: AdministratorCreate,
                          _: Principal = Depends(require_permission("admins.manage"))):
        if data.role not in ROLES:
            raise HTTPException(status_code=422, detail="Invalid administrator role")
        try:
            create_account(data.username, password_hasher.hash(data.password), data.role)
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        created = next(account for account in list_accounts() if account["username"] == data.username)
        emit_administrator_event(
            actor=_.subject, action="created", target=data.username,
            after={"username": data.username, "role": data.role, "enabled": True},
        )
        return created

    @app.patch("/api/v1/admins/{username}")
    def change_administrator(username: str, data: AdministratorUpdate,
                              principal: Principal = Depends(require_permission("admins.manage"))):
        if data.role is not None and data.role not in ROLES:
            raise HTTPException(status_code=422, detail="Invalid administrator role")
        if data.password is None and data.role is None and data.enabled is None:
            raise HTTPException(status_code=422, detail="At least one administrator field must be changed")
        if username == principal.subject and (
            data.enabled is False or data.role not in (None, "super_admin")
        ):
            raise HTTPException(status_code=400, detail="You cannot disable or demote your own account")
        before = next((account for account in list_accounts()
                       if account["username"] == username), None)
        try:
            result = update_account(
                username, role=data.role,
                password_hash=password_hasher.hash(data.password) if data.password else None,
                enabled=data.enabled,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="Administrator not found") from exc
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        after = {"username": result["username"], "role": result["role"],
                  "enabled": bool(result["enabled"]),
                  "password_changed": data.password is not None}
        emit_administrator_event(actor=principal.subject, action="updated",
                                 target=username, before=before, after=after)
        return {"username": result["username"], "role": result["role"],
                "enabled": bool(result["enabled"])}

    @app.get("/api/v1/audit/events")
    def get_audit_events(limit: int = 100,
                         _: Principal = Depends(require_permission("admins.manage"))):
        if limit < 1 or limit > 500:
            raise HTTPException(status_code=422, detail="Limit must be between 1 and 500")
        return list_audit_events(limit)

    @app.get("/api/v1/audit/verify")
    def check_audit_integrity(_: Principal = Depends(require_permission("admins.manage"))):
        return verify_audit_chain()

    @app.post("/api/v1/auth/logout", status_code=204)
    def logout(principal: Principal = Depends(require_principal),
               authorization: str | None = Header(default=None)):
        secret, _ = _jwt_settings()
        _scheme, _, token = (authorization or "").partition(" ")
        claims = jwt.decode(
            token, secret, algorithms=["HS256"], issuer="simpleipa",
            audience="simpleipa-admin",
            options={"require": ["exp", "iat", "sub", "iss", "aud", "jti"]},
        )
        if claims.get("sub") != principal.subject:
            raise HTTPException(status_code=401, detail="Invalid session")
        revoke_session(claims["jti"], int(claims["exp"]))
        return Response(status_code=204)

    @app.get("/api/v1/users", response_model=list[UserRecord])
    def list_users(_: Principal = Depends(require_permission("users.read")), db: DirectoryProvider = Depends(get_directory)):
        try:
            return db.list_users()
        except DirectoryError as exc:
            map_directory_error(exc)

    @app.post("/api/v1/users", response_model=UserRecord, status_code=201)
    def create_user(data: UserCreate, _: Principal = Depends(require_permission("users.write")), db: DirectoryProvider = Depends(get_directory)):
        try:
            return db.create_user(data)
        except DirectoryError as exc:
            map_directory_error(exc)

    @app.get("/api/v1/groups", response_model=list[GroupRecord])
    def list_groups(_: Principal = Depends(require_permission("groups.read")), db: DirectoryProvider = Depends(get_directory)):
        try:
            return db.list_groups()
        except DirectoryError as exc:
            map_directory_error(exc)

    @app.post("/api/v1/groups", response_model=GroupRecord, status_code=201)
    def create_group(data: GroupCreate, _: Principal = Depends(require_permission("groups.write")), db: DirectoryProvider = Depends(get_directory)):
        try:
            return db.create_group(data)
        except DirectoryError as exc:
            map_directory_error(exc)

    @app.get("/api/v1/dns/zones")
    def list_dns_zones(_: Principal = Depends(require_permission("dns.read")), db: DirectoryProvider = Depends(get_directory)):
        try:
            return db.list_dns_zones()
        except DirectoryError as exc:
            map_directory_error(exc)

    @app.post("/api/v1/dns/zones", status_code=201)
    def create_dns_zone(data: DNSZoneCreate, _: Principal = Depends(require_permission("dns.write")), db: DirectoryProvider = Depends(get_directory)):
        try:
            return db.create_dns_zone(data.name)
        except DirectoryError as exc:
            map_directory_error(exc)

    @app.get("/api/v1/dns/zones/{zone}/records", response_model=list[DNSRecord])
    def list_dns_records(zone: str, name: str = "@", _: Principal = Depends(require_permission("dns.read")), db: DirectoryProvider = Depends(get_directory)):
        try:
            return db.list_dns_records(zone, name)
        except DirectoryError as exc:
            map_directory_error(exc)

    @app.post("/api/v1/dns/zones/{zone}/records", response_model=DNSRecord, status_code=201)
    def create_dns_record(zone: str, data: DNSRecordCreate, _: Principal = Depends(require_permission("dns.write")), db: DirectoryProvider = Depends(get_directory)):
        try:
            return db.create_dns_record(zone, data)
        except DirectoryError as exc:
            map_directory_error(exc)

    @app.get("/api/v1/certificates", response_model=list[CertificateRecord])
    def list_certificates(_: Principal = Depends(require_permission("certificates.read")), db: DirectoryProvider = Depends(get_directory)):
        try:
            return db.list_certificates()
        except DirectoryError as exc:
            map_directory_error(exc)

    @app.post("/api/v1/certificates/requests", response_model=CertificateRequestResult, status_code=201)
    def request_certificate(data: CertificateRequest, _: Principal = Depends(require_permission("certificates.write")), db: DirectoryProvider = Depends(get_directory)):
        try:
            return db.request_certificate(data)
        except DirectoryError as exc:
            map_directory_error(exc)

    return app


app = create_app()
