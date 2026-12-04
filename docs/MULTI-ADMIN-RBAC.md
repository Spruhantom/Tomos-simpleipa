# Multi-administrator RBAC

SimpleIPA supports multiple named API administrators through server-side
configuration. Each identity has an Argon2 password hash and one role. The API
checks the current configured role on every authenticated request; a role is
never trusted from a client-supplied JWT claim. Changing or removing an account
therefore takes effect on its next request, even if its short-lived token has
not expired.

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
shell history or a world-readable file. Restart the API after changing the
configuration. Do not reuse passwords between administrator accounts.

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

The `administrator` role currently has the same resource permissions as
`super_admin`. The distinction is reserved for a later administrator-account
management capability: only `super_admin` should be allowed to create, disable
or assign roles to other administrators. That account-management API is not
part of this increment.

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
- Logout revokes only the current token. Password changes and administrator
  disablement still require changing the configured account; dedicated
  all-session administrative workflows are not yet implemented.
- Account provisioning is currently operator-managed configuration, not a
  dashboard workflow. The API does not expose password hashes or account
  configuration.
- This is application-level RBAC for the SimpleIPA API. It does not replace
  FreeIPA's own privilege, role and permission model. Production deployment
  must also use a dedicated least-privilege FreeIPA service identity.

Review this design before exposing the API to untrusted networks. The next
security increment should add Super Admin-only account lifecycle operations,
session revocation, and explicit audit events for administrator and role
changes.
