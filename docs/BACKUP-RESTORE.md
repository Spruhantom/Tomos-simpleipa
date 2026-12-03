# Backup and restore

## Goal

Provide a guarded workflow for protecting and recovering a FreeIPA deployment without reimplementing FreeIPA's directory, CA or replication backup logic.

FreeIPA remains authoritative for backup and restore. SimpleIPA invokes the supported `ipa-backup` and `ipa-restore` utilities rather than copying LDAP databases, Dogtag state or IPA-managed files itself.

## Implemented CLI increment

Run locally on the FreeIPA server:

```text
simpleipa backup preflight
simpleipa backup create --type full
simpleipa backup create --type data
simpleipa backup list
simpleipa restore preflight --backup <backup-id>
simpleipa restore apply --backup <backup-id>
```

The backup preflight checks that the native tools and FreeIPA server configuration are present and that the destination directory (or its parent) is writable with free space available. It does not create directories or otherwise modify the host.

Backup creation requires root and interactive confirmation. Full backups are the recommended disaster-recovery choice; data-only backups are narrower. SimpleIPA reports success only when the native command exits successfully and exactly one new backup directory can be identified.

Restore preflight checks the selected backup directory, its FreeIPA header and the presence of `ipa-restore`. Restore requires root and the exact confirmation phrase `RESTORE <backup-name>`. The native FreeIPA restore command remains responsible for its own detailed compatibility checks and prompts.

## Safety boundaries

- SimpleIPA does not copy or edit LDAP databases, Dogtag state, replication changelogs or IPA-managed files.
- SimpleIPA does not stop or start FreeIPA services independently during backup.
- The web API and dashboard do not execute backup or restore. These are local root-operated CLI actions.
- Never put passwords, Kerberos tickets, keytabs or encryption private keys in logs or API responses.
- Keep a separate secured copy of backups; a backup stored only on the IPA server is not disaster recovery.
- Do not promise individual LDAP-entry recovery, automatic rollback or automatic replica recovery.
- A full restore is tied to the original host and IPA version. Multi-master recovery has deployment-wide replication implications and must be planned by an operator.

## Not yet implemented

- Scheduled backups, remote storage, retention policies and automated backup verification.
- Managed encryption-key lifecycle or dashboard backup management.
- Automatic host/version compatibility reporting before restore.
- Post-restore health checks and durable audit events.
- Replica coordination, point-in-time object recovery or automatic rollback.

## Validation plan

- Unit-test command construction, metadata parsing, exit-code handling and refusal paths with mocked subprocesses.
- Test non-root execution, missing tools, unreadable metadata, insufficient space, interrupted commands and failed native commands.
- Verify paths and arguments are passed as argument arrays, never interpolated into a shell command.
- In the disposable KVM/libvirt lab, create a test user and DNS record, take a backup, perform a controlled restore, and verify identity, DNS, Kerberos, CA visibility and service health.
- Test multi-master behaviour separately before claiming replica-safe recovery.
- Record exact OS, FreeIPA version, backup type and restore result. Mocked tests are not evidence of a successful live restore.

## References

- [FreeIPA backup and restore guidance](https://www.freeipa.org/page/V3/Backup_and_Restore)
- [ipa-restore manual](https://manpages.debian.org/unstable/freeipa-server/ipa-restore.1.en.html)
