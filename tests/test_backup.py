import tempfile
import unittest
from pathlib import Path
from subprocess import CompletedProcess
from types import SimpleNamespace
from unittest.mock import Mock

from simpleipa.backup import (
    backup_preflight, create_backup, list_backups, restore_backup, restore_preflight,
)
from simpleipa.server_setup import Check


class BackupTests(unittest.TestCase):
    def test_preflight_is_read_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            parent = Path(tmp) / "existing-parent"
            parent.mkdir()
            target = parent / "backup"
            checks = backup_preflight(
                backup_dir=target,
                which=lambda name: f"/usr/sbin/{name}",
                exists=lambda path: True,
                is_dir=lambda path: Path(path).is_dir(),
                writable=lambda path, mode: True,
                disk_usage=lambda path: SimpleNamespace(free=5 * 1024 ** 3),
            )
            self.assertTrue(all(check.ok for check in checks), checks)
            self.assertFalse(target.exists())

    def test_lists_full_and_data_backups_and_reads_header(self):
        with tempfile.TemporaryDirectory() as tmp:
            full = Path(tmp) / "ipa-full-2026-12-03-10-00-00"
            data = Path(tmp) / "ipa-data-2026-12-03-11-00-00"
            full.mkdir()
            data.mkdir()
            (full / "header").write_text("type=full\nhost=ipa.example.test\n")
            (data / "header").write_text("type=data\n")
            entries = list_backups(tmp)
        self.assertEqual({entry.backup_type for entry in entries}, {"full", "data"})
        self.assertEqual(next(e for e in entries if e.backup_type == "full").metadata["host"],
                         "ipa.example.test")

    def test_backup_requires_confirmation_and_root(self):
        with self.assertRaises(RuntimeError):
            create_backup(confirm=False, euid=0)
        with self.assertRaises(PermissionError):
            create_backup(confirm=True, euid=1000, preflight_checks=[])

    def test_creates_full_backup_using_native_utility(self):
        with tempfile.TemporaryDirectory() as tmp:
            def run(command, **kwargs):
                self.assertEqual(command, ["/usr/sbin/ipa-backup"])
                folder = Path(tmp) / "ipa-full-2026-12-03-12-00-00"
                folder.mkdir()
                (folder / "header").write_text("host=ipa.example.test\n")
                return CompletedProcess(command, 0)
            result = create_backup(
                confirm=True, euid=0, backup_dir=tmp,
                which=lambda name: f"/usr/sbin/{name}", run=run,
                preflight_checks=[Check("preflight", True, "ok")],
            )
        self.assertEqual(result.backup_type, "full")

    def test_creates_data_backup_with_data_flag(self):
        with tempfile.TemporaryDirectory() as tmp:
            def run(command, **kwargs):
                self.assertEqual(command, ["/usr/sbin/ipa-backup", "--data"])
                folder = Path(tmp) / "ipa-data-2026-12-03-12-00-00"
                folder.mkdir()
                (folder / "header").write_text("type=data\n")
                return CompletedProcess(command, 0)
            result = create_backup(
                "data", confirm=True, euid=0, backup_dir=tmp,
                which=lambda name: f"/usr/sbin/{name}", run=run,
                preflight_checks=[Check("preflight", True, "ok")],
            )
        self.assertEqual(result.backup_type, "data")

    def test_restore_preflight_rejects_missing_header(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "ipa-full-invalid"
            folder.mkdir()
            with self.assertRaisesRegex(ValueError, "header"):
                restore_preflight(folder, which=lambda name: "/usr/sbin/ipa-restore")

    def test_restore_requires_exact_confirmation_and_root(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "ipa-full-test"
            folder.mkdir()
            (folder / "header").write_text("host=ipa.example.test\n")
            with self.assertRaisesRegex(RuntimeError, "RESTORE"):
                restore_backup(folder, confirm="yes", euid=0,
                               which=lambda name: "/usr/sbin/ipa-restore")
            with self.assertRaises(PermissionError):
                restore_backup(folder, confirm="RESTORE ipa-full-test", euid=1000,
                               which=lambda name: "/usr/sbin/ipa-restore")

    def test_restore_invokes_native_utility_without_shell(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "ipa-full-test"
            folder.mkdir()
            (folder / "header").write_text("host=ipa.example.test\n")
            runner = Mock()
            restore_backup(folder, confirm="RESTORE ipa-full-test", euid=0,
                           which=lambda name: "/usr/sbin/ipa-restore", run=runner)
        self.assertEqual(runner.call_args.args[0][0], "/usr/sbin/ipa-restore")
        self.assertTrue(runner.call_args.kwargs["check"])


if __name__ == "__main__":
    unittest.main()
