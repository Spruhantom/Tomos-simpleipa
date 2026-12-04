"""Structured audit events with a persistent, hash-chained integrity record."""
from __future__ import annotations

import hashlib
import json
import logging
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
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

GENESIS_HASH = "0" * 64


def _database_path() -> Path:
    return Path(os.getenv("SIMPLEIPA_SESSION_DB", "/var/lib/simpleipa/sessions.sqlite3"))


def _connect() -> sqlite3.Connection:
    path = _database_path()
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    connection = sqlite3.connect(path, timeout=5)
    connection.row_factory = sqlite3.Row
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    connection.execute(
        """CREATE TABLE IF NOT EXISTS audit_events (
            sequence INTEGER PRIMARY KEY AUTOINCREMENT,
            event_json TEXT NOT NULL,
            previous_hash TEXT NOT NULL,
            event_hash TEXT NOT NULL UNIQUE
        )"""
    )
    connection.commit()
    return connection


def _canonical(event: dict[str, Any]) -> str:
    return json.dumps(event, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _append_integrity_record(event: dict[str, Any]) -> str:
    """Append one event to a serialized SHA-256 chain in the shared SQLite store."""
    connection = _connect()
    try:
        connection.execute("BEGIN IMMEDIATE")
        previous = connection.execute(
            "SELECT event_hash FROM audit_events ORDER BY sequence DESC LIMIT 1"
        ).fetchone()
        previous_hash = previous["event_hash"] if previous else GENESIS_HASH
        event_json = _canonical(event)
        event_hash = hashlib.sha256((previous_hash + event_json).encode("utf-8")).hexdigest()
        connection.execute(
            "INSERT INTO audit_events(event_json,previous_hash,event_hash) VALUES (?,?,?)",
            (event_json, previous_hash, event_hash),
        )
        connection.commit()
        return event_hash
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def list_audit_events(limit: int = 100) -> list[dict[str, Any]]:
    connection = _connect()
    try:
        rows = connection.execute(
            "SELECT sequence,event_json,previous_hash,event_hash FROM audit_events ORDER BY sequence DESC LIMIT ?",
            (limit,),
        ).fetchall()
        return [
            {"sequence": row["sequence"], "event": json.loads(row["event_json"]),
             "previous_hash": row["previous_hash"], "event_hash": row["event_hash"]}
            for row in rows
        ]
    finally:
        connection.close()


def verify_audit_chain() -> dict[str, Any]:
    """Verify event hashes, predecessor links and sequence continuity."""
    connection = _connect()
    try:
        rows = connection.execute(
            "SELECT sequence,event_json,previous_hash,event_hash FROM audit_events ORDER BY sequence ASC"
        ).fetchall()
    finally:
        connection.close()
    previous_hash = GENESIS_HASH
    expected_sequence = 1
    for row in rows:
        if row["sequence"] != expected_sequence or row["previous_hash"] != previous_hash:
            return {"valid": False, "events_checked": expected_sequence - 1,
                    "failed_sequence": row["sequence"]}
        calculated = hashlib.sha256(
            (previous_hash + row["event_json"]).encode("utf-8")
        ).hexdigest()
        if calculated != row["event_hash"]:
            return {"valid": False, "events_checked": expected_sequence - 1,
                    "failed_sequence": row["sequence"]}
        try:
            parsed = json.loads(row["event_json"])
            if _canonical(parsed) != row["event_json"]:
                raise ValueError("Non-canonical event")
        except (TypeError, ValueError, json.JSONDecodeError):
            return {"valid": False, "events_checked": expected_sequence - 1,
                    "failed_sequence": row["sequence"]}
        previous_hash = row["event_hash"]
        expected_sequence += 1
    return {"valid": True, "events_checked": len(rows), "failed_sequence": None,
            "head_hash": previous_hash}


def actor_from_authorization(authorization: str | None) -> str:
    """Return a verified JWT subject, or anonymous for absent/invalid tokens."""
    scheme, _, token = (authorization or "").partition(" ")
    secret = os.getenv("SIMPLEIPA_JWT_SECRET", "")
    if scheme.lower() != "bearer" or not token or len(secret) < 32:
        return "anonymous"
    try:
        claims = jwt.decode(
            token, secret, algorithms=["HS256"], issuer="simpleipa",
            audience="simpleipa-admin",
            options={"require": ["exp", "iat", "sub", "iss", "aud"]},
        )
    except jwt.PyJWTError:
        return "anonymous"
    subject = claims.get("sub")
    return subject if isinstance(subject, str) and subject else "anonymous"


def emit_event(event: dict[str, Any]) -> dict[str, Any]:
    """Persist a sanitized event in the integrity chain and emit its JSON line."""
    try:
        event_hash = _append_integrity_record(event)
        audit_logger.info(json.dumps({**event, "integrity_hash": event_hash},
                                     sort_keys=True, separators=(",", ":")))
    except (OSError, sqlite3.Error):
        # Keep the API available, but make audit persistence failure unmistakable.
        audit_logger.critical("audit.persistence_failure event=%s", event.get("event"), exc_info=True)
        audit_logger.info(_canonical(event))
    return event


def emit_api_event(
    *, request_id: str, actor: str, method: str, route: str, status_code: int,
) -> dict[str, Any]:
    """Emit one metadata-only request event."""
    event = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "event": "api.request",
        "request_id": request_id,
        "actor": actor,
        "method": method,
        "route": route,
        "status_code": status_code,
    }
    return emit_event(event)


def emit_administrator_event(
    *, actor: str, action: str, target: str,
    before: dict[str, Any] | None = None, after: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Record administrator lifecycle metadata without credentials or hashes."""
    event = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "event": "administrator.change",
        "actor": actor,
        "action": action,
        "target": target,
        "before": before,
        "after": after,
    }
    return emit_event(event)


def new_request_id() -> str:
    return str(uuid4())
