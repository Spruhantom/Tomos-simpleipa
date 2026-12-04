# Roadmap

## Foundation
- [x] Feature registry and dependency-aware dry-run planner
- [x] FastAPI and React dashboard foundation
- [x] Authenticated user/group management API boundary
- [x] FreeIPA JSON-RPC adapter foundation (mock-tested; live realm validation pending)
- [x] Rocky/AlmaLinux server preflight and guided interactive installation wrapper
- [x] FreeIPA service status health check
- [x] Authenticated DNS zone and A/AAAA/CNAME/TXT record API (mock-tested; live DNS validation pending)
- [x] Authenticated Dogtag certificate inventory and CSR request API (mock-tested; live CA validation pending)
- [x] Dashboard certificate request and inventory screens
- [x] Guarded FreeIPA-native backup creation, inventory and restore CLI (mock-tested; live recovery pending)

## Next
- [x] Add backup/restore command and metadata unit tests
- [ ] Execute disposable KVM/libvirt backup-and-restore drill on Rocky Linux and AlmaLinux
- [ ] Execute end-to-end DNS, Kerberos, TLS and client-enrolment acceptance checks
- [x] Add dashboard DNS zone and record management screens
- [x] Document backup/restore safety model and operator workflow
- [x] Add guarded interactive Ubuntu/Debian client enrolment wrapper
- [ ] Execute real Ubuntu/Debian client enrolment in the disposable VM lab
- [x] Add structured, secret-safe API request audit events (unit-tested)
- [x] Add configured multi-administrator roles and API permission enforcement (automated tests added)
- [x] Add Super Admin-only administrator lifecycle management, password changes and all-session revocation
- [x] Add persistent per-session logout/revocation to the API
- [x] Add persistent hash-chained audit storage and administrator change events
- [x] Add Super Admin dashboard for administrator accounts and audit history
- [x] Add persistent account and peer-IP login throttling with temporary cooldowns\n- [ ] Add externally anchored audit checkpoints and signed audit exports
- [ ] Add replica and upgrade workflows

## Optional
- [ ] SMB client access
- [ ] Samba file-server domain-member integration
