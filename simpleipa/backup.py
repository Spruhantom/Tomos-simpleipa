"""Guarded wrappers for FreeIPA's native backup and restore utilities.

SimpleIPA deliberately does not copy or manipulate LDAP, Dogtag or IPA files
itself. Recovery remains delegated to the distribution's FreeIPA tools.
"""
from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Sequence

from .server_setup import Check

DEFAULT_BACKUP_DIR = Path("/var/lib/ipa/backup")


@dataclass(frozen=True)
class BackupInfo:
    name: str
    path: str
    backup_type: str
    metadata: dict[str, str]


def _tool(name: str, which: Callable[[str], str | None]) -> str:
    found = which(name)
    if not found:
        raise RuntimeError(f"Required FreeIPA utility '{name}' is not installed")
    return found


def _read_header(directory: Path) -> dict[str, str]:
    header = directory / "header"
    if not header.is_file():
        return {}
    metadata: dict[str, str] = {}
    for line in header.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        metadata[key.strip().lower()] = value.strip()
    return metadata


def list_backups(backup_dir: str | Path = DEFAULT_BACKUP_DIR) -> list[BackupInfo]:
    root = Path(backup_dir)
    if not root.is_dir():
        return []
    entries = []
    for path in sorted(root.iterdir(), key=lambda item: item.name, reverse=True):
        if not path.is_dir() or not path.name.startswith(("ipa-full-", "ipa-data-")):
            continue
        metadata = _read_header(path)
        kind = "full" if path.name.startswith("ipa-full-") else "data"
        entries.append(BackupInfo(path.name, str(path), kind, metadata))
    return entries


def backup_preflight(
    *,
    backup_dir: str | Path = DEFAULT_BACKUP_DIR,
    which: Callable[[str], str | None] = shutil.which,
    exists: Callable[[str | Path], bool] = Path.is_file,
    disk_usage: Callable[[str | Path], object] = shutil.disk_usage,
    is_dir: Callable[[str | Path], bool] = Path.is_dir,
    writable: Callable[[str | Path, int], bool] = os.access,
) -> list[Check]:
    checks: list[Check] = []
    backup_tool = which("ipa-backup")
    checks.append(Check("FreeIPA backup utility", bool(backup_tool),
                        "ipa-backup is available" if backup_tool else "ipa-backup was not found"))
    restore_tool = which("ipa-restore")
    checks.append(Check("FreeIPA restore utility", bool(restore_tool),
                        "ipa-restore is available" if restore_tool else "ipa-restore was not found"))
    configured = exists("/etc/ipa/default.conf")
    checks.append(Check("FreeIPA server configuration", configured,
                        "FreeIPA server configuration exists" if configured else
                        "/etc/ipa/default.conf was not found; this host may not be an IPA server"))
    root = Path(backup_dir)
    target = root if is_dir(root) else root.parent
    try:
        if not is_dir(target) or not writable(target, os.W_OK):
            raise OSError(f"{target} is not an existing writable directory")
        free = int(disk_usage(target).free)
        checks.append(Check("Backup destination", free > 0,
                            f"{root} has {free // (1024 ** 3)} GiB free"))
    except OSError as exc:
        checks.append(Check("Backup destination", False, f"Cannot use {root}: {exc}"))
    return checks


def create_backup(
    backup_type: str = "full",
    *,
    confirm: bool,
    euid: int | None = None,
    backup_dir: str | Path = DEFAULT_BACKUP_DIR,
    which: Callable[[str], str | None] = shutil.which,
    run: Callable[..., subprocess.CompletedProcess] = subprocess.run,
    preflight_checks: Sequence[Check] | None = None,
) -> BackupInfo:
    if backup_type not in {"full", "data"}:
        raise ValueError("Backup type must be 'full' or 'data'")
    if not confirm:
        raise RuntimeError("Backup creation requires explicit operator confirmation")
    if (os.geteuid() if euid is None else euid) != 0:
        raise PermissionError("Run FreeIPA backup as root")
    checks = list(preflight_checks) if preflight_checks is not None else backup_preflight(
        backup_dir=backup_dir, which=which
    )
    failed = [check for check in checks if not check.ok]
    if failed:
        raise RuntimeError("Backup preflight failed: " + "; ".join(c.name for c in failed))

    tool = _tool("ipa-backup", which)
    before = {entry.name for entry in list_backups(backup_dir)}
    command = [tool]
    if backup_type == "data":
        command.append("--data")
    run(command, check=True)
    created = [entry for entry in list_backups(backup_dir) if entry.name not in before]
    if len(created) != 1:
        raise RuntimeError("ipa-backup completed but SimpleIPA could not identify exactly one new backup")
    return created[0]


def restore_preflight(
    backup: str | Path,
    *,
    which: Callable[[str], str | None] = shutil.which,
) -> tuple[BackupInfo, list[Check]]:
    path = Path(backup).expanduser()
    if not path.is_absolute():
        path = DEFAULT_BACKUP_DIR / path
    path = path.resolve()
    if not path.is_dir():
        raise FileNotFoundError(f"Backup directory does not exist: {path}")
    if not path.name.startswith(("ipa-full-", "ipa-data-")):
        raise ValueError("Selected directory does not look like a FreeIPA backup")
    metadata = _read_header(path)
    if not metadata:
        raise ValueError("Backup metadata header is missing or unreadable")
    info = BackupInfo(
        name=path.name, path=str(path),
        backup_type="full" if path.name.startswith("ipa-full-") else "data",
        metadata=metadata,
    )
    tool = which("ipa-restore")
    checks = [
        Check("FreeIPA restore utility", bool(tool),
              "ipa-restore is available" if tool else "ipa-restore was not found"),
        Check("Backup metadata", True, "FreeIPA backup header is readable"),
    ]
    return info, checks


def restore_backup(
    backup: str | Path,
    *,
    confirm: str,
    euid: int | None = None,
    which: Callable[[str], str | None] = shutil.which,
    run: Callable[..., subprocess.CompletedProcess] = subprocess.run,
) -> None:
    info, checks = restore_preflight(backup, which=which)
    if (os.geteuid() if euid is None else euid) != 0:
        raise PermissionError("Run FreeIPA restore as root")
    if confirm != f"RESTORE {info.name}":
        raise RuntimeError(f"Restore requires the exact confirmation phrase: RESTORE {info.name}")
    failed = [check for check in checks if not check.ok]
    if failed:
        raise RuntimeError("Restore preflight failed: " + "; ".join(c.name for c in failed))
    tool = _tool("ipa-restore", which)
    # Keep stdin attached for upstream prompts; never invoke through a shell.
    run([tool, info.path], check=True)
