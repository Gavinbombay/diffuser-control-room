# Diffuser Control Room

Obsidian Telemetry Web UI with NUC system health and backup status. The Python 3 server uses the standard library and serves the UI from `index.html`.

## Run locally

Host only on loopback, behind Beacon as the authenticated reverse proxy. Do not expose the upstream Control Room port directly. Beacon must strip client-supplied identity headers and provide trusted identity headers itself.

```sh
python3 -B server.py \
  --bind 127.0.0.1:5825 \
  --diffuser-url http://127.0.0.1:5820 \
  --fleet-token-file /path/to/reader-credential
```

- `--diffuser-url` specifies the Diffuser HTTP origin.
- `--fleet-token-file` specifies a local file containing the fleet read credential. Keep it outside the repository and restrict access to the service account. Its default location is `~/.config/diffuser/control-room-ro.token`.
- `--fleet-admin-token-file` optionally selects a separate administrative credential file for authorized fleet operations.

## Local health endpoints

- `GET /api/backup-status` reports allowlisted systemd backup timer and service status, including last and next run information when available.
- `GET /api/local-doctor` reports a cached local health summary: overall status, failed units, root disk usage and NPU state. It runs `~/.local/bin/homelab-doctor` in local-only JSON mode with MCP disabled.

Both endpoints report unavailable data gracefully when their local dependencies are absent.

## Tests

```sh
python3 -B -m unittest discover -s tests -v
```
