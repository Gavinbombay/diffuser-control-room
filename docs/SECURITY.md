# Security

## Deployment boundary

- Bind the Control Room to `127.0.0.1` only. The server enforces this constraint. Beacon terminates TLS and provides the external SSO boundary; never publish the backend listener directly.
- Beacon must strip client-supplied identity headers and establish identity and role itself on the upstream hop. The server trusts that private hop. Restrict local access to trusted processes.
- Do not bypass Beacon's access controls. Keep upstream Diffuser and local credential files protected by appropriate host permissions.

## Read-only diagnostics

`/api/backup-status` and `/api/local-doctor` accept GET and HEAD only. Neither starts backups, changes systemd units, or performs remediation.

- Backup status is derived from a fixed set of systemd properties on the nightly backup timer and service. Only validated states, results, and timestamps are exposed. No unit environment, journal output, backup contents, or command stderr is returned.
- Local doctor uses a fixed local-only, no-MCP command. Only the validated health status, failed-unit count, root disk usage, and NPU service status are exposed. The raw JSON, arbitrary diagnostic text, and stderr are not returned. The five-second timeout and 15-second single-flight cache (including failures) bound repeated diagnostic work.
- Both report unavailable data explicitly, without echoing raw subprocess errors. Unknown field values are represented as null.

## Privileged operations

Drain and resume through the card-action endpoint require a trusted Beacon owner identity or a matching configured admin bearer credential for authorized automation. The server additionally requires an available admin credential for the upstream action. Non-operators are rejected before invoking Diffuser. JSON input, permitted actions, and known worker identifiers are checked before mutation. The returned result is limited to confirmed worker admission state; unexpected upstream responses are treated as failures.

The same operator gate protects guest-pass management and other card actions. Proxied fleet operations use Diffuser's own authorization. The UI is not itself an authorization boundary.

## Credential and data handling

- Never commit, log, display, or paste reader/admin credentials, enrollment credentials, production configuration contents, or sensitive job payloads. Store credentials outside the repository in access-restricted files, and use least-privilege reader credentials for telemetry.
- Overview and job inspection use safe metadata projections. Job inputs and outputs are excluded from the job detail interface. Document and proxied JSON responses apply credential filtering and redaction; raw opaque fleet data bodies are not relayed.
- Owner-authorized guest-pass creation is an intentional exception: its response delivers the newly issued scoped credential to the operator. Existing/listed credentials and server credentials are not intended to be disclosed. Treat newly issued guest passes as secrets and share only with the intended recipient.
- HTTP responses set `Cache-Control: no-store`, `X-Content-Type-Options: nosniff`, a restrictive content security policy, and `Referrer-Policy: no-referrer`. The server suppresses request logging and internal exception details. The embedded console is restricted to same-origin framing.

## Reporting and verification

Report suspected disclosure, unauthorized operations, or boundary failures privately to the service owner. Include the affected component, expected and observed behavior, and sanitized reproduction context. Do not include live credentials or private payloads in reports, commits, or test fixtures.

Run `python3 -B -m unittest discover -s tests -v` before submitting changes. Tests use synthetic markers to check that sensitive data is not echoed and validate diagnostic restrictions, failure handling, caching, and owner authorization. These tests cover the Control Room contracts, not the live Beacon configuration or the restorability of backups.
