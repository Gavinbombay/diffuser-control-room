# Contributing to Diffuser Control Room

Thank you for contributing to Diffuser Control Room. Keep the server zero-dependency, loopback-only, and strictly redacting sensitive payloads.

## Branching & Commit Style

- Create a short-lived branch off `main` (for example, `feat/gpu-card-meter`, `fix/csp-header`, or `docs/quickstart`).
- Use [Conventional Commits](https://www.conventionalcommits.org/) for commit messages and PR titles:
  - `feat(<scope>): ...`
  - `fix(<scope>): ...`
  - `docs(<scope>): ...`
  - `test(<scope>): ...`
  - `refactor(<scope>): ...`
  - `chore(<scope>): ...`

## Local Verification

Before opening a pull request, run the offline checks matching `.github/workflows/ci.yml`:

```sh
# 1. Bytecode compile check
python3 -B -m py_compile server.py tests/test_server.py

# 2. Run all 14 offline unit tests (no live cluster required)
python3 -B -m unittest discover -s tests -v

# 3. Optional lint check with ruff (via uvx)
uvx ruff check server.py tests/test_server.py
```

## Hygiene & Security

- Run the repository hygiene scanner (`crew-scan.py`) when available and verify `0` hits before pushing.
- Never commit reader/admin tokens, enrollment credentials, production configs, or private LAN IPs.
- Preserve strict `127.0.0.1` binding, `Cache-Control: no-store`, CSP headers, secret redaction, and Beacon/admin operator gates.
- Keep zero external runtime dependencies and zero frontend build steps.
- Avoid em dashes and en dashes in docs, comments, and commit messages.
