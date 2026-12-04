# Security design baseline

- TLS for all dashboard/API traffic; secure cookies and modern session controls.
- No passwords, keytabs, private keys or enrolment secrets in logs or configuration exports.
- Short-lived, single-use enrolment credentials; bind enrolment to expected host identity.
- Least-privilege service identities; no browser-to-LDAP access.
- Validate and authorise every object-level operation.
- Audit administrative changes with actor, target, timestamp and outcome.
- Back up supported configuration and directory state before disruptive operations.
- Do not silently disable SELinux, firewalls, certificate validation or time checks.
- Treat DNS and time synchronisation as authentication-critical prerequisites.


## Administrator login throttling

- Apply persistent, transactional failure counters per normalised username and direct peer IP.
- Use bounded rolling windows and temporary cooldowns; never permanently lock an administrator through failed login attempts.
- Return generic authentication failures for unknown usernames, incorrect passwords and active throttles.
- Ignore client-supplied forwarding headers. Reverse-proxy deployments must restrict direct API access and overwrite forwarded headers.
- Store only hashes of account/IP throttle keys in the protected SQLite database.
- Keep network-level rate limiting and monitoring in place as additional defence.
