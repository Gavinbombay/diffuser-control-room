# Diffuser Control Room Security Audit

- **Auditor:** Codex Luna (`gpt-6-luna`, `reasoning effort: high`, Cloudflare Security Audit Skill)
- **Baseline audited:** `22bcb308332b4edaf3b1e7e5a36629b15e4c215e` (2026-11-26) + multi-GPU per-card telemetry update (2026-11-27).
- **Scope:** `server.py`, `index.html`, and `tests/test_server.py`.

## Result

- **open_confirmed:** 0
- **open_needs_validation:** 0
- **verdict:** CLEAN_PASS

## Verified Security Controls

- **Loopback-only binding**: `server.py` enforces `127.0.0.1` bind only; public access is terminated through Beacon TLS and SSO.
- **Read-only diagnostics**: `/api/backup-status` and `/api/local-doctor` accept `GET`/`HEAD` only, allowlist systemd/diagnostic fields, bound execution with 5s timeouts and 15s single-flight caching, and never echo raw subprocess stderr.
- **Operator-gated mutations**: Drain/resume and guest-pass issuance require a trusted Beacon owner header or matching configured admin bearer credential, validated before upstream Diffuser dispatch.
- **Secret redaction & headers**: Responses apply credential filtering, exclude job inputs/outputs from detail projections, and emit `Cache-Control: no-store`, `X-Content-Type-Options: nosniff`, strict CSP, and `Referrer-Policy: no-referrer`.

## Test Verification

- `python3 -B -m unittest discover -s tests -v`: **14 passed, 0 failed** (including multi-GPU per-card utilization and VRAM accounting coverage).
