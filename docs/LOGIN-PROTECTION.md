# Administrator login protection

SimpleIPA applies persistent throttling to `POST /api/v1/auth/login` using the same protected SQLite database configured by `SIMPLEIPA_SESSION_DB`.

## Default policy

- Five failed attempts for a normalised username within 15 minutes trigger a 15-minute temporary cooldown for that username.
- Twenty failed attempts from one direct peer IP within 15 minutes trigger a 15-minute cooldown for that IP.
- The account and IP buckets are independent; either active cooldown blocks the login.
- Successful authentication clears the matching username and peer-IP buckets.
- Unknown usernames and incorrect passwords receive the same HTTP 401 response and message. A configured password hash is still verified for unknown usernames to reduce timing-based username discovery.
- Forwarded headers such as `X-Forwarded-For` are ignored. The API uses the direct network peer address only.

The cooldown is temporary, not a permanent account disable. This reduces the risk of an attacker permanently locking out an administrator, although an attacker who can repeatedly reach the API may still cause temporary denial of service against a targeted username.

## Configuration

Optional environment variables:

| Variable | Default | Allowed range |
|---|---:|---:|
| `SIMPLEIPA_LOGIN_ACCOUNT_FAILURES` | 5 | 1–100 |
| `SIMPLEIPA_LOGIN_IP_FAILURES` | 20 | 1–1000 |
| `SIMPLEIPA_LOGIN_WINDOW_SECONDS` | 900 | 60–86400 |
| `SIMPLEIPA_LOGIN_LOCK_SECONDS` | 900 | 60–86400 |

Invalid values fail the login-protection operation rather than silently disabling throttling. Keep `SIMPLEIPA_SESSION_DB` on protected local storage with restrictive filesystem permissions and include it in the protected backup plan.

## Reverse proxies

The API deliberately does not trust client-supplied forwarding headers. If deployed behind a reverse proxy, restrict network access so only the trusted proxy can connect to the API, and configure the proxy to overwrite forwarding headers. Until an explicit trusted-proxy configuration is implemented, throttling will use the proxy's direct peer IP, meaning all users behind that proxy share the IP bucket.

## Operational notes

- Throttling state is shared across API workers and survives restarts because it is stored in SQLite.
- Updates are serialized with SQLite write transactions to avoid concurrent attempts bypassing the threshold.
- Old rows are pruned during login operations; only hashes of usernames and IP addresses are stored.
- Passwords, bearer tokens and raw usernames/IP addresses are not stored in this table.
- This is an application-level safeguard, not a replacement for network-level rate limiting, TLS, monitoring or an upstream WAF.
