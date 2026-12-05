<p align="center"><img src="docs/assets/diffuser-control-room-mark.svg" alt="Diffuser Control Room mark" width="88"></p>

# Diffuser Control Room

### Live fleet telemetry. Zero build step.

[![License: MIT](docs/badges/license.svg)](LICENSE) [![Tests: 14 passed](docs/badges/build.svg)](#quickstart) [![Security Audit: CLEAN PASS](docs/badges/audit.svg)](AUDIT.md)

![Diffuser Control Room dark glass GPU telemetry console](docs/assets/diffuser-control-room-hero.png)

**Diffuser Control Room is an official zero-dependency, zero-build-step operations dashboard (`server.py` + single-file `index.html`) for [Diffuser](https://github.com/Gavinbombay/Diffuser), delivering live per-card multi-GPU utilization, VRAM meters, secret-redacted job history, and Beacon-gated operator controls strictly over loopback (`127.0.0.1`).**

[3-Command Quickstart](#3-command-quickstart) · [For AI agents](#for-ai-agents) · [Architecture](#architecture) · [Lessons Learned](#lessons-learned) · [How it works](HOW-IT-WORKS.md) · [Changelog](CHANGELOG.md) · [Security](SECURITY.md) · [Audit](AUDIT.md)

## 3-Command Quickstart

Verify and launch with zero external packages using `uv` (or plain `python3`):

```sh
# 1. Run all 14 offline unit tests (no live cluster required)
uv run --no-project python3 -B -m unittest discover -s tests -v

# 2. Launch bound strictly to loopback behind your TLS reverse proxy (Beacon)
uv run --no-project python3 server.py   --bind 127.0.0.1:5825 --diffuser-url http://127.0.0.1:5820 --fleet-token-file /path/to/reader-token.json

# 3. Query live fleet workers and per-GPU telemetry over loopback
curl -s http://127.0.0.1:5825/api/ecosystem/overview | python3 -m json.tool
```

Thin Python telemetry snippet (stdlib only):

```python
import json, urllib.request
overview = json.loads(urllib.request.urlopen("http://127.0.0.1:5825/api/ecosystem/overview", timeout=5).read())
print("Workers:", len(overview.get("workers", [])), "Jobs:", len(overview.get("jobs", [])))
```

## Features

- **Zero dependencies & zero frontend build**: Pure Python 3 standard library HTTP server (`server.py`) plus a single self-contained `index.html`.
- **Multi-GPU per-card visual meters**: Automatically scales worker cards on multi-GPU hosts to show a `N GPUs` badge, peak worker GPU utilization, and an individual utilization + VRAM usage bar for every GPU card (`GPU 0`, `GPU 1`, ...).
- **Safe operational telemetry**: Combines live Diffuser `/v1/fleet/workers` and job history with read-only systemd service status, nightly backup status, and local host doctor probes.
- **Operator-gated lifecycle controls**: Drain/resume workers and issue scoped guest passes only when authenticated via trusted Beacon owner identity or admin bearer token.
- **Loopback-only & secret-redacting**: Enforces `127.0.0.1` binding, strips sensitive payloads from job detail views, and emits strict CSP and `no-store` headers.

## For AI agents

Read-only telemetry endpoints exposed on `http://127.0.0.1:5825`:

| Endpoint | Method | Purpose |
|---|---|---|
| `/api/ecosystem/overview` | `GET` | Aggregated fleet workers (with per-GPU `util_pct`, `gpu_util_pct`, `vram_used_bytes`, `vram_free_bytes`, `vram_total_bytes`), recent jobs, services, skills, lessons, and MCP bridges |
| `/api/backup-status` | `GET` | Read-only nightly off-host backup timer/service status |
| `/api/local-doctor` | `GET` | Cached (15s single-flight) read-only host health summary |
| `/api/job-detail?job_id=<id>` | `GET` | Safe job metadata projection (excludes raw inputs/outputs) |

## Architecture

```mermaid
flowchart LR
    Browser["Operator Browser"] -->|"HTTPS + SSO"| Beacon["Beacon Edge TLS Proxy"]
    Beacon -->|"127.0.0.1:5825"| Server["Control Room (server.py)"]
    Server -->|"Reader / Admin Bearer"| Diffuser["Diffuser Router (127.0.0.1:5820)"]
    Server -->|"Read-Only Subprocess Probes"| Host["Local Systemd + Host Doctor"]
```

## Lessons Learned

- **Peak multi-GPU utilization matters**: When a dual-GPU worker runs an always-on LLM on `GPU 1` and image/render jobs on `GPU 0`, showing only `GPU 0` utilization makes the worker look idle. Deriving worker-level utilization from the peak of `gpus_live` and rendering a dedicated utilization + VRAM bar for every card makes multi-GPU saturation immediately obvious.
- **Retire offline workers without losing job history**: Removing a decommissioned machine from active worker enrollment while retaining historical job records keeps the `#fleet` grid uncluttered without breaking past job receipts.
- **Always bind loopback behind edge TLS**: Binding strictly to `127.0.0.1` and delegating TLS termination and SSO to Beacon eliminates raw LAN exposure and keeps the dashboard server minimal and auditable.

## Quickstart

```sh
# 1. Run the 14 offline unit tests (no live cluster required)
python3 -B -m unittest discover -s tests -v

# 2. Launch bound strictly to loopback (behind your TLS reverse proxy)
python3 server.py \
  --bind 127.0.0.1:5825 \
  --diffuser-url http://127.0.0.1:5820 \
  --fleet-token-file /path/to/reader-token.json
```

## Security notes

Bind only to `127.0.0.1` behind a trusted TLS/SSO reverse proxy such as [Beacon](https://github.com/Gavinbombay/Beacon). See [DESIGN.md](DESIGN.md), [AUDIT.md](AUDIT.md), and [docs/SECURITY.md](docs/SECURITY.md).

## License

MIT License. See [LICENSE](LICENSE) and [NOTICE](NOTICE).
