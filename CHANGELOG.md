# Changelog

All notable changes to Diffuser Control Room are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added
- `HOW-IT-WORKS.md` architecture walkthrough and offline unit test CI workflow (`.github/workflows/ci.yml`).
- Community templates (`CONTRIBUTING.md`, root `SECURITY.md`, GitHub issue forms, and pull request template).
- Top-of-fold 3-command quickstart with `uv` one-liners and thin Python/`curl` telemetry snippets.

## [1.0.0] - 2026-11-27

### Added
- Initial audited public release of Diffuser Control Room, a zero-dependency Python 3 stdlib operations dashboard (`server.py` + single-file `index.html`) for [Diffuser](https://github.com/Gavinbombay/Diffuser).
- Multi-GPU per-card telemetry rendering (`N GPUs` badge, peak worker GPU utilization, and per-card utilization + VRAM meters).
- Safe read-only diagnostic endpoints (`/api/ecosystem/overview`, `/api/backup-status`, `/api/local-doctor`, `/api/job-detail`) with 15-second single-flight caching and secret redaction.
- Operator-gated drain/resume and scoped guest-pass controls requiring trusted Beacon owner identity or configured admin bearer credential.
- Loopback-only (`127.0.0.1`) binding enforcement, strict CSP and `Cache-Control: no-store` headers, and 14 offline unit tests (`tests/test_server.py`).
- Repository design assets (`docs/assets/`, `docs/badges/`) and security/design docs (`DESIGN.md`, `AUDIT.md`, `docs/SECURITY.md`, `NOTICE`).
