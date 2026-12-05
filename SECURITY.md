# Security Policy

## Supported Versions

| Version | Supported |
| --- | --- |
| `1.0.x` | Yes |

## Reporting a Vulnerability

Please report suspected security vulnerabilities, authorization bypasses, or credential disclosure issues privately through GitHub Security Advisories on this repository (`https://github.com/Gavinbombay/diffuser-control-room/security/advisories/new`) or privately to the maintainer before opening a public issue.

Include:
- Affected endpoint or UI view (`server.py` or `index.html`)
- Expected vs observed security boundary behavior
- Sanitized reproduction steps (never include live tokens or private payloads)

## Deployment & Boundary Policy

For full details on loopback-only binding, Beacon SSO header trust boundaries, read-only diagnostics, operator gates, and credential redaction, see [docs/SECURITY.md](docs/SECURITY.md), [DESIGN.md](DESIGN.md), and [AUDIT.md](AUDIT.md).
