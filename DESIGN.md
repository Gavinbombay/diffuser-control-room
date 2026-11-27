# Design

## Architecture

```text
Browser
   | HTTPS / SSO
Beacon
   | private loopback HTTP
Control Room (server.py + index.html)
   |-- Diffuser: health, fleet inventory, jobs, console and operator actions
   |-- systemd: service and nightly backup metadata
   |-- homelab doctor: local-only diagnostics (cached)
   `-- local sources: skills, lessons and MCP bridge inventory
```

`ControlRoom` uses `ThreadingHTTPServer` and an explicit route dispatcher. It serves the static dashboard at `/`, builds JSON views of local and upstream data, and proxies selected Diffuser fleet routes. The browser uses same-origin requests and requires no build pipeline. Beacon owns the external TLS and identity boundary; the Control Room rejects non-loopback bind addresses.

## Read interfaces

| Method and path | Purpose |
| --- | --- |
| `GET /api/ecosystem/overview` | Normalized fleet, service, skills, lessons, MCP and identity data. |
| `GET /api/ecosystem/status` | Legacy inventory response. |
| `GET /api/ecosystem/job?job_id=...` | Selected job metadata, including state, timing and error code; no input or output payloads. |
| `GET /api/ecosystem/skill?name=...` | Selected skill document. |
| `GET /api/ecosystem/lesson?file=...` | Selected lesson document. |
| `GET /api/backup-status` | Nightly backup timer and service status. |
| `GET /api/local-doctor` | Small NUC health projection. |
| `GET /v1/fleet/ui` | Same-origin Diffuser console. |

Diffuser health is read independently of the credentialed worker and job feeds. When those feeds are unavailable, the health summary can still be displayed. The browser requests overview, backup status, and local doctor concurrently; each diagnostic has its own request timeout and unavailable state.

### Nightly backup status

The backup adapter uses read-only `systemctl show` against `nuc-offhost-backup.timer` and `nuc-offhost-backup.service` with an explicit property allowlist and a two-second timeout. Only the following fields are returned:

- `available`, `timer_state`, `service_state`, `last_run_result`
- `last_run_ms`, `last_trigger_ms`, `next_trigger_ms` (UTC epoch milliseconds or null)

Unrecognized values become null. An apparent success without a recorded run is not reported as a successful backup. Missing units, invalid command output, and command failures yield `available: false` with null detail fields. This reports scheduler and execution metadata, not backup contents or proof of restorability.

### Local doctor

The doctor adapter invokes the installed `homelab-doctor` with `--local-only --no-mcp --json`, a five-second timeout, and a minimal environment. Its response is a projection of the validated report, not the report itself:

- `available` and `status` (`PASS`, `WARN`, or `FAIL`)
- `failed_units`, `root_disk_percent`, `npu_service_status`

A matching health status and exit code can represent a valid warning or failure. Unrecognized detail values become null; unavailable or invalid reports return `available: false` and null detail fields.

The server holds a lock across cache lookup and refresh, so concurrent requests share a single probe. The 15-second TTL uses a monotonic clock and starts after completion. Unavailable responses are cached too. The cache is in process memory and stores only the projected fields. Both diagnostic routes accept GET and HEAD; they reject POST and do not perform maintenance operations.

## Operator actions

`POST /api/ecosystem/card-action` accepts a worker identifier and an allowed action. For drain/resume, the server checks operator authorization, confirms the target worker exists, and asks Diffuser to change worker admission. Drain stops new admissions; resume enables admission. The server reports success only when Diffuser confirms the expected worker and status (`draining` or `active`). Admission conflicts return HTTP 409; an invalid confirmation returns HTTP 502.

Other card actions use Diffuser's worker lifecycle capability with a verified GPU target. Guest-pass management is also operator-gated. The selected console and fleet proxy routes retain upstream authorization rather than injecting Control Room operator credentials.

## Test and maintenance model

The standard library test suite exercises the HTTP contracts against a fake Diffuser and controlled local data. It checks allowlisted projections, unknown and unavailable states, cache expiry and concurrent fetches, independent fleet health, safe job details, and drain/resume authorization and confirmation. CI runs the tests without starting a deployed instance.

## Lessons Learned (Multi-GPU Fleet Operations)

- **Aggregate peak utilization vs GPU 0 reporting**: On multi-GPU hosts, reporting only GPU 0 utilization at the worker level hides activity on secondary GPUs (for example, an LLM server running on GPU 1 while GPU 0 is idle). Computing worker-level `gpu_util_pct` as the peak across `gpus_live` while rendering an individual meter card per GPU eliminates blind spots.
- **Retiring decommissioned workers without erasing audit history**: Deleting a retired worker row from the live fleet worker table while preserving historical job rows keeps the active fleet view clean without breaking historical job inspection or SHA-256 receipts.
- **Loopback-only backend behind Beacon TLS**: Keeping the dashboard bound strictly to `127.0.0.1:5825` behind an edge reverse proxy with automatic ACME TLS and SSO avoids exposing raw LAN ports and centralizes authentication headers.
