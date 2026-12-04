# SimpleIPA

A simplified management and installation layer built around FreeIPA. SimpleIPA aims to make identity management approachable through a feature-driven server setup, a simple client enrolment experience and a new administration dashboard.

## Initial support targets

- **Servers:** Rocky Linux and AlmaLinux
- **Clients:** Ubuntu and Debian
- **Core features:** users/groups, DNS, certificates, Linux client management, SSH public keys and sudo rules
- **Optional roadmap:** SMB client access and Samba file-server integration

## Current foundation

- Declarative feature registry and dependency graph
- Configuration validation and dry-run planning CLI
- Server/client role and platform checks
- Example server and client configurations
- Architecture, security and development documentation
- Unit tests

## Development quick start

```bash
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -e .
python -m unittest discover -s tests -v
simpleipa plan examples/server.json
```

The planner is **dry-run only**. It does not install packages, change system configuration or enrol machines.

## API and dashboard

The FastAPI management API and React/Vite dashboard now include administrator login, short-lived signed sessions, user/group management, DNS zone and record management, certificate inventory and CSR submission, and a Kerberos-authenticated FreeIPA JSON-RPC adapter. The adapter requires verified HTTPS and remains fail-closed when no FreeIPA URL is configured. See [FreeIPA adapter and authentication](docs/FREEIPA-ADAPTER.md), [DNS management](docs/DNS-MANAGEMENT.md) and [Certificate management](docs/CERTIFICATE-MANAGEMENT.md) for configuration, supported record types and remaining production safeguards.

Install API test dependencies with `python -m pip install -e ".[test]"` and run `python -m unittest discover -s tests -v`. For the dashboard, run `cd dashboard && npm install && npm run dev`.

## Rocky Linux / AlmaLinux server setup

A guarded setup workflow is available: `simpleipa server preflight` checks Rocky/AlmaLinux prerequisites without changing the host, and `simpleipa server install` requires root and explicit confirmation before handing over to the interactive `ipa-server-install`. Ubuntu/Debian clients have `simpleipa client preflight` and `simpleipa client enrol`; the latter installs `freeipa-client`, checks LDAP SRV discovery and launches interactive `ipa-client-install`. Credentials are entered locally and are never stored by SimpleIPA. See [Server setup](docs/SERVER-SETUP.md) and [Client enrolment](docs/CLIENT-ENROLMENT.md).

## Backup and restore

The guarded CLI wraps FreeIPA's own backup and restore tools; SimpleIPA does not copy LDAP databases or Dogtag state itself. Run locally as root on the FreeIPA server:

```bash
simpleipa backup preflight
simpleipa backup create --type full
simpleipa backup create --type data
simpleipa backup list
simpleipa restore preflight --backup ipa-full-YYYY-MM-DD-HH-MM-SS
simpleipa restore apply --backup ipa-full-YYYY-MM-DD-HH-MM-SS
```

Backup preflight is non-mutating. Creation and restore require interactive confirmation. Restore additionally requires typing the exact `RESTORE <backup-name>` phrase. A restore is disruptive; multi-master recovery must be planned across the deployment. FreeIPA enforces its own compatibility and restore constraints. The commands have mocked unit coverage; a real backup/restore drill in the disposable KVM/libvirt lab is still required before production use. SimpleIPA does not yet provide scheduled backups, remote storage, retention deletion, dashboard restore or automatic replica recovery. See [Backup and restore design](docs/BACKUP-RESTORE.md).

## Administrator roles

The API supports multiple configured administrator accounts with Super Admin, Administrator, DNS Manager and Read Only roles. Role checks are enforced on every protected API route, and permissions are resolved from current server-side configuration rather than trusted from JWT claims. Configure `SIMPLEIPA_ADMIN_ACCOUNTS` with Argon2 password hashes; the legacy single-admin environment variables remain supported. The API also supports immediate per-session logout through a persistent SQLite revocation store (`SIMPLEIPA_SESSION_DB`). See [Multi-administrator RBAC](docs/MULTI-ADMIN-RBAC.md) for setup and permission boundaries. Super Admins can manage administrator accounts through the `/api/v1/admins` API; password and role changes invalidate existing sessions.

## Administrator login protection

Administrator login uses persistent account and peer-IP throttling with temporary cooldowns, generic failure responses and no trust in client-supplied forwarding headers. See [Administrator login protection](docs/LOGIN-PROTECTION.md) for policy, configuration and reverse-proxy guidance.

## API audit logging

The API emits structured JSON audit events for management requests, including a verified actor (when authenticated), route template, status and server-generated request ID. Credentials, tokens, request bodies and query strings are deliberately excluded. Events go to standard error for collection by systemd/journald or the deployment log collector. See [API audit logging](docs/AUDIT-LOGGING.md) for the event format and operational limits.

## Security boundaries

- Never collect or store user passwords in configuration files.
- Do not expose FreeIPA LDAP credentials or Kerberos keytabs to the dashboard.
- Dashboard/API operations must use least-privilege service identities and supported FreeIPA interfaces.
- Treat enrolment tokens as short-lived, single-use secrets.
- Keep Samba domain-member functionality distinct from an Active Directory domain controller role.

See [Architecture](docs/ARCHITECTURE.md), [Security design](docs/SECURITY-DESIGN.md), [Installation](docs/INSTALLATION.md) and [Roadmap](docs/ROADMAP.md).
