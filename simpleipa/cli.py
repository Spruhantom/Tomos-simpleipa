import argparse
import json
import subprocess
import sys
from pathlib import Path

from .planner import build_plan, ConfigurationError
from .server_setup import ServerConfig, preflight, install_server, server_health
from .client_setup import ClientConfig, preflight as client_preflight, enrol_client
from .backup import backup_preflight, create_backup, list_backups, restore_preflight, restore_backup


def _server_config(args):
    realm = args.realm or args.domain.upper()
    return ServerConfig(args.hostname, args.domain, realm, args.setup_dns)


def _add_server_options(parser):
    parser.add_argument("--hostname", required=True, help="Server FQDN, e.g. ipa.example.test")
    parser.add_argument("--domain", required=True, help="Identity DNS domain, e.g. example.test")
    parser.add_argument("--realm", help="Kerberos realm (defaults to DOMAIN in uppercase)")
    parser.add_argument("--setup-dns", action="store_true", help="Install and configure the integrated DNS service")


def _client_config(args):
    realm = args.realm or args.domain.upper()
    return ClientConfig(args.hostname, args.server, args.domain, realm)


def _add_client_options(parser):
    parser.add_argument("--hostname", required=True, help="Client FQDN, e.g. client.example.test")
    parser.add_argument("--server", required=True, help="FreeIPA server FQDN, e.g. ipa.example.test")
    parser.add_argument("--domain", required=True, help="Identity DNS domain, e.g. example.test")
    parser.add_argument("--realm", help="Kerberos realm (defaults to DOMAIN in uppercase)")


def _print_checks(checks):
    for check in checks:
        marker = "PASS" if check.ok else "FAIL"
        print(f"[{marker}] {check.name}: {check.detail}")
    return 0 if all(check.ok for check in checks) else 2


def _print_backup(info):
    print(json.dumps({
        "name": info.name, "path": info.path, "type": info.backup_type,
        "metadata": info.metadata,
    }, indent=2))


def main(argv=None):
    parser = argparse.ArgumentParser(prog="simpleipa")
    sub = parser.add_subparsers(dest="command", required=True)

    plan = sub.add_parser("plan", help="validate configuration and print a dry-run plan")
    plan.add_argument("config", type=Path)

    server = sub.add_parser("server", help="Rocky/AlmaLinux FreeIPA server operations")
    server_sub = server.add_subparsers(dest="server_command", required=True)
    check = server_sub.add_parser("preflight", help="check server prerequisites without changing the host")
    _add_server_options(check)
    install = server_sub.add_parser("install", help="guided FreeIPA server installation")
    _add_server_options(install)
    server_sub.add_parser("health", help="check FreeIPA service health")

    client = sub.add_parser("client", help="Ubuntu/Debian FreeIPA client operations")
    client_sub = client.add_subparsers(dest="client_command", required=True)
    client_check = client_sub.add_parser("preflight", help="check client prerequisites without changing the host")
    _add_client_options(client_check)
    client_enrol = client_sub.add_parser("enrol", help="install and interactively enrol this Linux client")
    _add_client_options(client_enrol)

    backup = sub.add_parser("backup", help="FreeIPA-native backup operations")
    backup_sub = backup.add_subparsers(dest="backup_command", required=True)
    backup_sub.add_parser("preflight", help="check backup prerequisites without changing the host")
    backup_sub.add_parser("list", help="list local FreeIPA backups")
    backup_create = backup_sub.add_parser("create", help="create a FreeIPA backup")
    backup_create.add_argument("--type", choices=("full", "data"), default="full")

    restore = sub.add_parser("restore", help="guarded FreeIPA recovery operations")
    restore_sub = restore.add_subparsers(dest="restore_command", required=True)
    restore_check = restore_sub.add_parser("preflight", help="inspect a backup before recovery")
    restore_check.add_argument("--backup", required=True)
    restore_apply = restore_sub.add_parser("apply", help="restore a FreeIPA backup (disruptive)")
    restore_apply.add_argument("--backup", required=True)

    args = parser.parse_args(argv)
    try:
        if args.command == "plan":
            config = json.loads(args.config.read_text(encoding="utf-8"))
            result = build_plan(config)
            print(json.dumps({
                "mode": "dry-run", "role": result.role, "platform": result.platform,
                "features": list(result.features), "actions": list(result.actions),
                "system_modified": False,
            }, indent=2))
            return 0

        if args.command == "server" and args.server_command in {"preflight", "install"}:
            config = _server_config(args)
            checks = preflight(config)
            status = _print_checks(checks)
            if status:
                return status
            if args.server_command == "preflight":
                print("Preflight complete. No system changes were made.")
                return 0
            print("\nFreeIPA will now be installed using the vendor interactive installer.")
            print("You will be prompted locally for Directory Manager and IPA admin passwords.")
            print("This tool does not collect or save those passwords.")
            answer = input("Continue with package installation and setup? [y/N] ").strip().lower()
            if answer not in {"y", "yes"}:
                print("Cancelled; no changes were made.")
                return 1
            install_server(config, confirm=True, preflight_checks=checks)
            print("FreeIPA installer completed. Run 'simpleipa server health' to verify services.")
            return 0

        if args.command == "client" and args.client_command in {"preflight", "enrol"}:
            config = _client_config(args)
            checks = client_preflight(config)
            status = _print_checks(checks)
            if status:
                return status
            if args.client_command == "preflight":
                print("Preflight complete. No system changes were made.")
                return 0
            print("\nThe FreeIPA client packages will be installed and the upstream interactive enrolment will start.")
            print("Enter enrolment credentials only in the FreeIPA installer prompt; SimpleIPA does not collect or save them.")
            answer = input("Continue with client package installation and enrolment? [y/N] ").strip().lower()
            if answer not in {"y", "yes"}:
                print("Cancelled; no changes were made.")
                return 1
            enrol_client(config, confirm=True, preflight_checks=checks)
            print("Client enrolment completed. Verify identity lookup with 'id <username>' and check SSSD status.")
            return 0

        if args.command == "server" and args.server_command == "health":
            return _print_checks(server_health())

        if args.command == "backup":
            if args.backup_command == "list":
                print(json.dumps([
                    {"name": item.name, "path": item.path, "type": item.backup_type,
                     "metadata": item.metadata}
                    for item in list_backups()
                ], indent=2))
                return 0
            checks = backup_preflight()
            status = _print_checks(checks)
            if status:
                return status
            if args.backup_command == "preflight":
                print("Backup preflight complete. No system changes were made.")
                return 0
            print(f"\nThis will create a {args.type} backup using FreeIPA's native ipa-backup utility.")
            answer = input("Continue? [y/N] ").strip().lower()
            if answer not in {"y", "yes"}:
                print("Cancelled; no changes were made.")
                return 1
            _print_backup(create_backup(args.type, confirm=True, preflight_checks=checks))
            return 0

        if args.command == "restore":
            if args.restore_command == "preflight":
                info, checks = restore_preflight(args.backup)
                _print_backup(info)
                return _print_checks(checks)
            info, checks = restore_preflight(args.backup)
            _print_backup(info)
            print("\nWARNING: restore is disruptive and may replace directory state.")
            print("Multi-master recovery requires a coordinated operator-led plan.")
            phrase = f"RESTORE {info.name}"
            answer = input(f"Type exactly '{phrase}' to continue: ").strip()
            restore_backup(args.backup, confirm=answer)
            print("FreeIPA restore command completed. Run 'simpleipa server health' and validate clients/replicas.")
            return 0

    except (OSError, json.JSONDecodeError, ConfigurationError, ValueError,
            RuntimeError, PermissionError, subprocess.SubprocessError) as exc:
        print(f"simpleipa: error: {exc}", file=sys.stderr)
        return 2
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
