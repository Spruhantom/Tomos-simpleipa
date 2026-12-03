"""Structured, secret-safe API audit events.

Events are emitted as JSON lines to stderr so systemd/journald or the
deployment's log collector can persist and forward them. Request bodies,
query strings, cookies, credentials and bearer tokens are never recorded.
"""
from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

import jwt


audit_logger = logging.getLogger("simpleipa.audit")
audit_logger.setLevel(logging.INFO)
audit_logger.propagate = False
if not audit_logger.handlers:
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("%(message)s"))
    audit_logger.addHandler(handler)


def actor_from_authorization(authorization: str | None) -> str:
    """Return a verified JWT subject, or anonymous for absent/invalid tokens."""
    scheme, _, token = (authorization or "").partition(" ")
    secret = os.getenv("SIMPLEIPA_JWT_SECRET", "")
    if scheme.lower() != "bearer" or not token or len(secret) < 32:
        return "anonymous"
    try:
        claims = jwt.decode(
            token,
            secret,
            algorithms=["HS256"],
            issuer="simpleipa",
            audience="simpleipa-admin",
            options={"require": ["exp", "iat", "sub", "iss", "aud"]},
        )
    except jwt.PyJWTError:
        return "anonymous"
    subject = claims.get("sub")
    return subject if isinstance(subject, str) and subject else "anonymous"


def emit_api_event(
    *,
    request_id: str,
    actor: str,
    method: str,
    route: str,
    status_code: int,
) -> dict[str, Any]:
    """Emit one metadata-only event and return it for deterministic testing."""
    event = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "event": "api.request",
        "request_id": request_id,
        "actor": actor,
        "method": method,
        "route": route,
        "status_code": status_code,
    }
    audit_logger.info(json.dumps(event, sort_keys=True, separators=(",", ":")))
    return event


def new_request_id() -> str:
    return str(uuid4())
