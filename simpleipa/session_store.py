"""Persistent revocation for short-lived administrator sessions."""
from __future__ import annotations

import os
import sqlite3
from pathlib import Path


def _database_path() -> Path:
    return Path(os.getenv("SIMPLEIPA_SESSION_DB", "/var/lib/simpleipa/sessions.sqlite3"))


def _connect() -> sqlite3.Connection:
    path = _database_path()
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    connection = sqlite3.connect(path, timeout=5)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    connection.execute(
        """CREATE TABLE IF NOT EXISTS revoked_sessions (
            jti TEXT PRIMARY KEY,
            expires_at INTEGER NOT NULL
        )"""
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_revoked_sessions_expiry ON revoked_sessions(expires_at)"
    )
    connection.commit()
    return connection


def revoke_session(jti: str, expires_at: int) -> None:
    """Persist a token identifier until its original expiry."""
    if not jti or len(jti) > 128:
        raise ValueError("Invalid session identifier")
    connection = _connect()
    try:
        with connection:
            connection.execute("DELETE FROM revoked_sessions WHERE expires_at <= strftime('%s','now')")
            connection.execute(
                "INSERT OR REPLACE INTO revoked_sessions(jti, expires_at) VALUES (?, ?)",
                (jti, expires_at),
            )
    finally:
        connection.close()


def is_session_revoked(jti: str) -> bool:
    """Check revocation state on every request, across workers and restarts."""
    connection = _connect()
    try:
        row = connection.execute(
            "SELECT 1 FROM revoked_sessions WHERE jti = ? AND expires_at > strftime('%s','now')",
            (jti,),
        ).fetchone()
        return row is not None
    finally:
        connection.close()
