# API audit logging

SimpleIPA emits one structured JSON event for each request under `/api/v1/` and
additional security events for administrator account changes. Events are written
as JSON lines to standard error and appended to a persistent SHA-256 hash chain
in the protected SQLite database configured by `SIMPLEIPA_SESSION_DB`.

## Event fields

- UTC timestamp
- Event name (`api.request`)
- Server-generated request ID (also returned in `X-Request-ID`)
- Verified JWT subject, or `anonymous` when no valid bearer token is present
- HTTP method and registered route template
- HTTP response status

Route templates are used instead of concrete paths, so DNS zone names and other
user-supplied path values are not copied into the audit stream.

## Data deliberately excluded

The audit event does not include request or response bodies, query strings,
cookies, authorization headers, bearer tokens, passwords, keytabs or other
credentials. Login attempts are represented by route and status only; the
submitted username and password are not logged.

The public `/health` endpoint is excluded to avoid polluting the security log
with routine health probes.

## Operations

For a systemd deployment, collect the service's standard error through the
journal and apply the host's normal log retention, access-control and forwarding
policy. Restrict audit-log access: actor names, route usage and status codes are
still security-relevant metadata. Configure the service manager or log collector
to retain the stream according to the organisation's audit policy.

## Integrity chain

Each event is serialized as canonical JSON and stored with the preceding event's
hash and its own SHA-256 digest. Inserts are serialized in SQLite transactions.
Changing an event, changing its predecessor hash, reordering entries or deleting
an interior entry is detected by the verifier. The chain includes API request
metadata and administrator create/update events. Administrator change events
record actor, target, action and safe before/after fields; passwords and password
hashes are never recorded.

Super Admins can inspect the latest events with `GET /api/v1/audit/events?limit=100`
and verify the complete chain with `GET /api/v1/audit/verify`. The event API
returns at most 500 entries per request. Verification reports the first failing
sequence and the current chain head hash when valid.

The hash chain is tamper-evident, not tamper-proof. A privileged attacker who
can rewrite the database can also truncate the chain or recompute every hash.
For stronger assurance, periodically export and independently sign or store the
chain head in a separate security domain. Back up the SQLite database, restrict
its filesystem permissions and forward the JSON log stream to a separately
controlled collector. If persistent audit writes fail, SimpleIPA emits a
critical persistence-failure message to standard error; request handling remains
available, so operators must alert on that message.

The dashboard now includes a Super Admin-only audit viewer with integrity status.
Retention management and signed export workflows remain future work.
