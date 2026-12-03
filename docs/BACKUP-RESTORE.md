# Backup and restore design

## Goal

Provide a guarded, auditable workflow for protecting and recovering a FreeIPA deployment without reimplementing FreeIPA's directory, CA or replication backup logic.

FreeIPA remains the authority for backup and restore. SimpleIPA must invoke the supported `ipa-backup` and `ipa-restore` utilities rather than copying LDAP databases, Dogtag state or IPA-managed files itself.

## Scope of the first increment

- Read-only preflight that detects the host platform, FreeIPA installation, utility availability, hostname/FQDN, IPA version, backup directory and available disk space.
- Explicitly confirmed full or data-only backup through `ipa-backup`.
- Inventory of completed backups using metadata reported by FreeIPA, with no secrets or backup payloads exposed to the dashboard.
- Restore preflight that inspects the selected backup and checks host identity and IPA version compatibility where metadata is available.
- Restore only through a root-owned local CLI command, with a second explicit confirmation and a clear warning that restore is disruptive.
- Post-operation health checks for IPA services and a recorded success/failure audit event.

The first increment does not implement scheduled backups, remote storage, retention deletion, automatic encryption-key management, one-click dashboard restore, individual LDAP-entry recovery, replica orchestration or automatic rollback.

## Backup rules

1. Require root and a configured FreeIPA server.
2. Run the FreeIPA-supported backup utility; do not stop services or manipulate databases independently.
3. Prefer full backups for disaster recovery. Offer data-only backups only as a clearly labelled, narrower option.
4. Check free space before starting and report the destination.
5. Never include passwords, Kerberos tickets, keytabs or encryption private keys in SimpleIPA logs or API responses.
6. Do not report success until the command exits successfully and the resulting backup can be identified.
7. Recommend copying completed backups to a separately secured host or storage system. A backup on the same server is not disaster recovery.
8. Preserve FreeIPA's native backup encryption options; do not invent a home-grown encryption format.

## Restore safety

Restore is a recovery operation, not an ordinary dashboard write:

- Require a local root operator; the web API must not execute restore.
- Refuse to proceed when FreeIPA tools are missing, the backup cannot be identified, or known host/version compatibility checks fail.
- Display the backup type, timestamp, source host and IPA version before confirmation.
- Require an explicit confirmation phrase and make clear that services and directory state may be replaced.
- For multi-master deployments, stop and require an operator-led recovery plan. Restoring one master can affect replication and other masters may need coordinated recovery or reinitialisation.
- Do not promise point-in-time individual user/group recovery or automatic rollback.
- After restore, verify service health and provide the operator with next steps for clients, replicas and DNS.

FreeIPA documentation notes that full restores are tied to the original host and IPA version, and that restoring a master has replication implications. SimpleIPA must preserve these constraints rather than hide them.

## Proposed operator workflow

```text
simpleipa backup preflight
simpleipa backup create --type full
simpleipa backup list
simpleipa restore preflight --backup <backup-id>
simpleipa restore apply --backup <backup-id>
simpleipa backup verify --backup <backup-id>
```

These commands describe the intended interface; they are not implemented by this design document.

## Validation plan

- Unit-test command construction, metadata parsing, exit-code handling and refusal paths with mocked subprocesses.
- Verify no shell interpolation is used for paths or arguments.
- Test insufficient disk space, missing utilities, non-root execution, unknown backup metadata, mismatched host/version and interrupted commands.
- In the disposable KVM/libvirt lab, create a test user and DNS record, take a backup, perform a controlled restore, and verify identity, DNS, Kerberos, CA visibility and service health.
- Test multi-master behaviour separately before claiming replica-safe recovery.
- Record exact OS, FreeIPA version, backup type and restore result. Never claim live restore validation from mocked tests.

## References

- [FreeIPA backup and restore guidance](https://www.freeipa.org/page/V3/Backup_and_Restore)
- [ipa-restore manual](https://manpages.debian.org/unstable/freeipa-server/ipa-restore.1.en.html)
