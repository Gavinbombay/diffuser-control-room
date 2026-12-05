## Summary

<!-- Briefly describe what this PR changes and why. -->

## Checklist

- [ ] PR title follows Conventional Commits (`feat:`, `fix:`, `docs:`, `test:`, `refactor:`, `chore:`).
- [ ] Compilation and offline unit tests pass (`python3 -B -m py_compile server.py tests/test_server.py && python3 -B -m unittest discover -s tests -v`).
- [ ] Linter check (`uvx ruff check server.py tests/test_server.py`) reviewed for modified Python files.
- [ ] Hygiene check (`crew-scan.py`) passes with `0` hits; no tokens, credentials, or private LAN IPs introduced.
- [ ] Loopback-only (`127.0.0.1`), CSP/`no-store` headers, and operator authorization boundaries remain intact.
- [ ] Zero runtime dependencies and zero frontend build steps preserved.
