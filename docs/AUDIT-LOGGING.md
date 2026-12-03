# API audit logging

SimpleIPA emits one structured JSON event for each request under `/api/v1/`.
Events are written as JSON lines to standard error so systemd/journald or the
deployment's log collector can persist and forward them.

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

This increment provides request-level audit visibility. It does not yet provide
tamper-evident storage, a dashboard viewer, per-object before/after diffs,
retention management, export signing or a multi-administrator role model.
