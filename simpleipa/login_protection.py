"""Persistent, bounded login throttling for administrator authentication.

Limits are keyed by a normalised username and the direct peer IP. Forwarded
headers are deliberately ignored; deployments behind a proxy must ensure the
proxy is the only network peer allowed to reach the API.
"""
from __future__ import annotations

import hashlib
import os
import sqlite3
import time
from pathlib import Path


def _database_path() -> Path:
    return Path(os.getenv("SIMPLEIPA_SESSION_DB", "/var/lib/simpleipa/sessions.sqlite3"))


def _connect() -> sqlite3.Connection:
    path = _database_path()
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    connection = sqlite3.connect(path, timeout=5, isolation_level=None)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    connection.execute(
        """CREATE TABLE IF NOT EXISTS login_attempts (
            scope TEXT NOT NULL,
            subject_hash TEXT NOT NULL,
            window_started INTEGER NOT NULL,
            failures INTEGER NOT NULL,
            blocked_until INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY(scope, subject_hash)
        )"""
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_login_attempts_blocked ON login_attempts(blocked_until)"
    )
    return connection


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _limits() -> tuple[int, int, int, int]:
    """Return account threshold, IP threshold, rolling window and cooldown."""
    try:
        account_max = int(os.getenv("SIMPLEIPA_LOGIN_ACCOUNT_FAILURES", "5"))
        ip_max = int(os.getenv("SIMPLEIPA_LOGIN_IP_FAILURES", "20"))
        window = int(os.getenv("SIMPLEIPA_LOGIN_WINDOW_SECONDS", "900"))
        cooldown = int(os.getenv("SIMPLEIPA_LOGIN_LOCK_SECONDS", "900"))
    except ValueError as exc:
        raise RuntimeError("Login protection settings must be integers") from exc
    if not (1 <= account_max <= 100 and 1 <= ip_max <= 1000
            and 60 <= window <= 86400 and 60 <= cooldown <= 86400):
        raise RuntimeError("Login protection settings are outside safe bounds")
    return account_max, ip_max, window, cooldown


def _keys(username: str, client_ip: str) -> tuple[tuple[str, str], tuple[str, str]]:
    return (
        ("account", _digest(username.strip().casefold())),
        ("ip", _digest(client_ip or "unknown")),
    )


def is_rate_limited(username: str, client_ip: str, *, now: int | None = None) -> bool:
    """Check both buckets; expired rows are pruned during this operation."""
    current = int(time.time()) if now is None else int(now)
    connection = _connect()
    try:
        connection.execute("BEGIN IMMEDIATE")
        connection.execute(
            "DELETE FROM login_attempts WHERE blocked_until < ? AND window_started < ?",
            (current, current - 86400),
        )
        limited = False
        for scope, digest in _keys(username, client_ip):
            row = connection.execute(
                "SELECT blocked_until FROM login_attempts WHERE scope=? AND subject_hash=?",
                (scope, digest),
            ).fetchone()
            if row and int(row[0]) > current:
                limited = True
        connection.commit()
        return limited
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def record_login_failure(username: str, client_ip: str, *, now: int | None = None) -> None:
    """Atomically increment account and IP buckets and apply temporary cooldowns."""
    current = int(time.time()) if now is None else int(now)
    account_max, ip_max, window, cooldown = _limits()
    connection = _connect()
    try:
        connection.execute("BEGIN IMMEDIATE")
        connection.execute(
            "DELETE FROM login_attempts WHERE blocked_until < ? AND window_started < ?",
            (current, current - 86400),
        )
        for (scope, digest), maximum in zip(_keys(username, client_ip), (account_max, ip_max)):
            row = connection.execute(
                "SELECT window_started, failures FROM login_attempts WHERE scope=? AND subject_hash=?",
                (scope, digest),
            ).fetchone()
            if row is None or current - int(row[0]) >= window:
                started, failures = current, 1
            else:
                started, failures = int(row[0]), int(row[1]) + 1
            blocked_until = current + cooldown if failures >= maximum else 0
            connection.execute(
                """INSERT INTO login_attempts(scope,subject_hash,window_started,failures,blocked_until)
                   VALUES(?,?,?,?,?)
                   ON CONFLICT(scope,subject_hash) DO UPDATE SET
                     window_started=excluded.window_started,
                     failures=excluded.failures,
                     blocked_until=MAX(login_attempts.blocked_until,excluded.blocked_until)""",
                (scope, digest, started, failures, blocked_until),
            )
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def clear_login_failures(username: str, client_ip: str) -> None:
    """Clear both buckets after a successful login."""
    connection = _connect()
    try:
        with connection:
            connection.executemany(
                "DELETE FROM login_attempts WHERE scope=? AND subject_hash=?",
                _keys(username, client_ip),
            )
    finally:
        connection.close()
