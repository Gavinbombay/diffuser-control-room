# How Diffuser Control Room Works

## Overview

Diffuser Control Room is a zero-dependency Python standard-library operations server (`server.py`) and single-file web UI (`index.html`) for **Diffuser**. It binds strictly to loopback (`127.0.0.1:5825` by default) behind an edge TLS/SSO proxy such as **Beacon**, combining live fleet telemetry, per-card multi-GPU meters, read-only host diagnostics, and operator-gated worker actions.

## Step-by-Step Request Flow

1. **Startup and bind enforcement**: `server.py` parses `--bind`, `--diffuser-url`, `--fleet-token-file`, and optional `--fleet-admin-token-file`, validates that the bind host is loopback-only, and starts a `ThreadingHTTPServer`.
2. **Dashboard shell delivery**: `GET /` serves `index.html` with strict `Content-Security-Policy`, `Cache-Control: no-store`, and `X-Frame-Options` headers. There is no frontend build step or external CDN dependency.
3. **Concurrent browser polling**: The browser fetches `/api/ecosystem/overview`, `/api/backup-status`, and `/api/local-doctor` concurrently so slow or unavailable diagnostics never block fleet telemetry.
4. **Upstream Diffuser aggregation**: `server.py` reads Diffuser `/v1/health` independently of credentialed `/v1/fleet/workers` and job endpoints. Worker cards compute peak worker utilization across `gpus_live` and render individual utilization and VRAM bars per GPU card.
5. **Read-only host probes**:
   - `/api/backup-status` runs `systemctl show` on `nuc-offhost-backup.timer` and `nuc-offhost-backup.service` with a 2-second timeout and a strict property allowlist.
   - `/api/local-doctor` invokes `~/.local/bin/homelab-doctor --local-only --no-mcp --json` with a 5-second timeout and a 15-second single-flight in-memory cache so concurrent requests share one probe.
6. **Operator actions and proxy routes**: `POST /api/ecosystem/card-action` (`park`, `status`, `start_llm`, `stop_llm`, `drain`, `resume`) and `/api/ecosystem/guest-passes` verify trusted owner identity or admin bearer authorization before calling Diffuser. Proxied JSON routes (`/v1/fleet/...`) enforce size caps (`2 MiB` for fleet reads, `32 MiB` for proxy JSON) and redact known secrets before returning responses.

## Runtime Locations

| Component | Default Value | Purpose |
| --- | --- | --- |
| Bind address | `127.0.0.1:5825` (`--bind`) | Loopback-only HTTP listener behind Beacon TLS/SSO |
| Upstream Diffuser | `http://127.0.0.1:5820` (`--diffuser-url`) | Diffuser router API and fleet UI origin |
| Reader token file | `~/.config/diffuser/control-room-ro.token` (`--fleet-token-file`) | Read-only fleet token for overview and job feeds |
| Admin token file | Optional (`--fleet-admin-token-file`) | Operator token for drain/resume and guest-pass actions |
| Host doctor binary | `~/.local/bin/homelab-doctor` | Local-only host health probe (`15s` single-flight cache) |

## Health and Diagnostics Endpoints

- `GET /api/ecosystem/overview`: Normalized fleet workers (including per-card `gpus_live`), recent jobs, allowlisted systemd services, skills, lessons, and MCP bridges.
- `GET /api/ecosystem/job?job_id=<id>`: Safe job metadata projection (state, timing, error code; raw inputs and outputs stripped).
- `GET /api/backup-status`: Allowlisted backup timer/service state and UTC epoch millisecond timestamps (`GET`/`HEAD` only).
- `GET /api/local-doctor`: Projected host health (`PASS`, `WARN`, `FAIL`), failed unit count, root disk percent, and NPU service status (`GET`/`HEAD` only).

## Common Failure Modes

- **Non-loopback bind rejected**: Passing a non-loopback `--bind` address exits immediately with status `2` (`Control room configuration unavailable.`). Always bind to `127.0.0.1` and expose externally through Beacon.
- **Missing or unreadable reader token**: Diffuser `/v1/health` still renders, while credentialed worker and job feeds degrade cleanly without crashing the dashboard.
- **Drain or resume conflict**: `POST /api/ecosystem/card-action` returns HTTP `409` on upstream admission conflicts and HTTP `502` if Diffuser does not confirm the expected `draining` or `active` worker state.
- **Missing host doctor or backup units**: `/api/local-doctor` and `/api/backup-status` return `available: false` with `null` detail fields rather than HTTP 500 errors, and unavailable doctor results are cached for the 15-second TTL.
