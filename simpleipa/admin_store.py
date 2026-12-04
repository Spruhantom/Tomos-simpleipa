"""Persistent administrator registry backed by the protected SimpleIPA SQLite store."""
from __future__ import annotations

import os
import sqlite3
from pathlib import Path
from typing import Any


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
        """CREATE TABLE IF NOT EXISTS administrator_accounts (
            username TEXT PRIMARY KEY,
            password_hash TEXT NOT NULL,
            role TEXT NOT NULL,
            enabled INTEGER NOT NULL DEFAULT 1,
            session_version INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )"""
    )
    connection.commit()
    return connection


def _as_account(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "password_hash": row["password_hash"],
        "role": row["role"],
        "enabled": bool(row["enabled"]),
        "session_version": int(row["session_version"]),
    }


def load_accounts(configured: dict[str, dict[str, str]]) -> dict[str, dict[str, Any]]:
    """Seed from protected environment configuration once, then use the DB as source of truth."""
    connection = _connect()
    try:
        with connection:
            count = connection.execute("SELECT COUNT(*) FROM administrator_accounts").fetchone()[0]
            if count == 0:
                connection.executemany(
                    "INSERT INTO administrator_accounts(username,password_hash,role) VALUES (?,?,?)",
                    [(name, account["password_hash"], account["role"]) for name, account in configured.items()],
                )
        rows = connection.execute(
            "SELECT username,password_hash,role,enabled,session_version FROM administrator_accounts"
        ).fetchall()
        return {row["username"]: _as_account(row) for row in rows if row["enabled"]}
    finally:
        connection.close()


def list_accounts() -> list[dict[str, Any]]:
    connection = _connect()
    try:
        rows = connection.execute(
            "SELECT username,role,enabled,created_at,updated_at FROM administrator_accounts ORDER BY username"
        ).fetchall()
        return [dict(row) for row in rows]
    finally:
        connection.close()


def create_account(username: str, password_hash: str, role: str) -> None:
    connection = _connect()
    try:
        with connection:
            connection.execute(
                "INSERT INTO administrator_accounts(username,password_hash,role) VALUES (?,?,?)",
                (username, password_hash, role),
            )
    except sqlite3.IntegrityError as exc:
        raise ValueError("An administrator with that username already exists") from exc
    finally:
        connection.close()


def update_account(username: str, *, role: str | None = None,
                   password_hash: str | None = None, enabled: bool | None = None) -> dict[str, Any]:
    connection = _connect()
    try:
        connection.execute("BEGIN IMMEDIATE")
        row = connection.execute(
            "SELECT username,role,enabled FROM administrator_accounts WHERE username=?",
            (username,),
        ).fetchone()
        if row is None:
            connection.rollback()
            raise KeyError(username)
        next_role = role if role is not None else row["role"]
        next_enabled = int(enabled) if enabled is not None else int(row["enabled"])
        if row["enabled"] and row["role"] == "super_admin" and (
            not next_enabled or next_role != "super_admin"
        ):
            remaining = connection.execute(
                """SELECT COUNT(*) FROM administrator_accounts
                   WHERE enabled=1 AND role='super_admin' AND username<>?""",
                (username,),
            ).fetchone()[0]
            if remaining == 0:
                connection.rollback()
                raise ValueError("Cannot disable or demote the last enabled Super Admin")
        connection.execute(
            """UPDATE administrator_accounts
               SET role=?, password_hash=COALESCE(?,password_hash), enabled=?,
                   session_version=session_version+1, updated_at=CURRENT_TIMESTAMP
               WHERE username=?""",
            (next_role, password_hash, next_enabled, username),
        )
        updated = connection.execute(
            "SELECT username,role,enabled,session_version FROM administrator_accounts WHERE username=?",
            (username,),
        ).fetchone()
        connection.commit()
        return dict(updated)
    finally:
        connection.close()
