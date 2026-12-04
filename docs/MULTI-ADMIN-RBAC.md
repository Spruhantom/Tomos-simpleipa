# Multi-administrator RBAC

SimpleIPA bootstraps named API administrators from protected server-side configuration into a persistent SQLite registry. Each identity has an Argon2 password hash and one role. After the initial bootstrap, the registry is the source of truth and account changes are managed through Super Admin-only API endpoints. The API checks the current account role and session version on every authenticated request; neither role nor account status is trusted from a client-supplied JWT claim.

## Configuration

Set `SIMPLEIPA_JWT_SECRET` to a random secret of at least 32 characters and
configure `SIMPLEIPA_ADMIN_ACCOUNTS` as a JSON object:

```json
{
  "tom": {
    "password_hash": "$argon2id$...",
    "role": "super_admin"
  },
  "dns-operator": {
    "password_hash": "$argon2id$...",
    "role": "dns_manager"
  },
  "auditor": {
    "password_hash": "$argon2id$...",
    "role": "read_only"
  }
}
```

Generate each password hash locally using the installed project dependencies:

```bash
python -c 'from getpass import getpass; from pwdlib import PasswordHash; print(PasswordHash.recommended().hash(getpass()))'
```

Store the JSON and signing secret in the service manager's protected
environment/secret store, not in source control, dashboard configuration,
shell history or a world-readable file. The JSON is used only to seed an empty
administrator database; subsequent account changes are persisted in the SQLite
registry. Back up and protect the database alongside the session-revocation
store. Do not reuse passwords between administrator accounts.

For backwards compatibility, when `SIMPLEIPA_ADMIN_ACCOUNTS` is unset, the
existing `SIMPLEIPA_ADMIN_USERNAME` and `SIMPLEIPA_ADMIN_PASSWORD_HASH`
variables continue to configure one `super_admin` account.

## Roles

| Role | API permissions |
|---|---|
| `super_admin` | Read and write users, groups, DNS and certificates |
| `administrator` | Read and write users, groups, DNS and certificates |
| `dns_manager` | Read and write DNS zones and records only |
| `read_only` | Read users, groups, DNS and certificates; no writes |

The `administrator` role currently has the same directory resource permissions
as `super_admin`, but cannot manage administrator accounts. Only `super_admin`
can list, create, change roles/passwords, or disable administrator accounts.

## Security behaviour and limitations

- Every protected API route declares a permission requirement and returns
  HTTP 403 when the authenticated role lacks it.
- Missing or invalid bearer tokens return HTTP 401.
- Unknown or malformed account configuration fails closed.
- The API resolves the role from current server configuration on each request;
  editing JWT claims cannot grant additional permissions.
- Removing an account or lowering its role invalidates its previous access
  immediately on subsequent API requests.
- Sessions remain short-lived (15 minutes). `POST /api/v1/auth/logout` revokes
  the presented session immediately using a persistent SQLite revocation store.
- The revocation database is shared by API workers and survives restarts. Set
  `SIMPLEIPA_SESSION_DB` to a protected persistent path; the default is
  `/var/lib/simpleipa/sessions.sqlite3`. The service account must be able to
  create the parent directory. The database file is restricted to owner access
  where the operating system permits.
- Logout revokes only the current token. Password changes, role changes and
  account disablement increment a per-account session version, invalidating all
  previously issued tokens for that account.
- The API exposes `GET/POST /api/v1/admins` and `PATCH /api/v1/admins/{username}`.
  Passwords must be at least 12 characters. Password hashes are never returned.
- A Super Admin cannot disable or demote their own account, and the store
  prevents disabling or demoting the last enabled Super Admin.
- This is application-level RBAC for the SimpleIPA API. It does not replace
  FreeIPA's own privilege, role and permission model. Production deployment
  must also use a dedicated least-privilege FreeIPA service identity.

Review this design before exposing the API to untrusted networks. Remaining
security work includes tamper-evident audit storage, explicit before/after
administrator change events, login throttling and deployment-level recovery
procedures for the administrator registry.
