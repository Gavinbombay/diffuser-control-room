"""Control Room HTTP contracts against isolated local fixtures."""

from concurrent.futures import ThreadPoolExecutor
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import server


BACKUP_OUTPUT = b"""Id=nuc-offhost-backup.timer
LoadState=loaded
ActiveState=active
Result=success
LastTriggerUSec=Thu 2026-11-26 07:00:00 UTC
NextElapseUSecRealtime=Fri 2026-11-27 07:00:00 UTC

Id=nuc-offhost-backup.service
LoadState=loaded
ActiveState=inactive
Result=success
ExecMainExitTimestamp=Thu 2026-11-26 07:00:25 UTC
"""


class FakeDiffuser(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def respond(self):
        body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
        self.server.requests.append((self.command, self.path, self.headers.get("Authorization"), body))
        status, payload = self.server.responses.get((self.command, self.path), (404, {}))
        data = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    do_GET = do_POST = respond


class ServerTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.marker = "canary-" + uuid4().hex
        reader = root / "reader"
        reader.write_text(self.marker)
        self.upstream = ThreadingHTTPServer(("127.0.0.1", 0), FakeDiffuser)
        self.upstream.requests = []
        self.upstream.responses = {
            ("GET", "/health"): (200, {"fleet": {"fleet_dispatch_allowed": True,
                "workers_total": 6, "workers_active": 5, "workers_draining": 1,
                "workers_offline": 0, "capabilities_count": 22, "extra": self.marker},
                "private": self.marker}),
            ("GET", "/v1/fleet/workers"): (200, {"workers": []}),
            ("GET", "/v1/fleet/jobs?limit=25"): (200, {"jobs": []}),
        }
        self.start(self.upstream)
        self.room = server.ControlRoom(("127.0.0.1", 0),
            diffuser_url="http://127.0.0.1:" + str(self.upstream.server_port),
            sources=server.Sources(root / "skills", root / "hermes", root / "lessons", root / "bridges"),
            fleet_token_file=reader, fleet_admin_token_file=reader)
        self.start(self.room)

    def start(self, httpd):
        thread = threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": .02}, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 2)
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)

    def request(self, path, method="GET", body=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.room.server_port, timeout=3)
        try:
            conn.request(method, path, body=body, headers=headers or {})
            response = conn.getresponse()
            data = response.read()
            self.assertNotIn(self.marker.encode(), data)
            self.assertEqual(response.getheader("Cache-Control"), "no-store")
            return response.status, json.loads(data) if data else None
        finally:
            conn.close()

    def backup_reply(self, output=BACKUP_OUTPUT, returncode=0):
        return subprocess.CompletedProcess([], returncode, output, self.marker.encode())

    def test_backup_status_reads_only_allowlisted_properties(self):
        output = BACKUP_OUTPUT + ("Environment=" + self.marker + "\n").encode()
        with patch.object(server.subprocess, "run", return_value=self.backup_reply(output)) as run:
            status, data = self.request("/api/backup-status")
            self.assertEqual(status, 200)
            self.assertEqual(data, {"available": True, "timer_state": "active", "service_state": "inactive",
                "last_run_result": "success", "last_run_ms": 1795676425000,
                "last_trigger_ms": 1795676400000, "next_trigger_ms": 1795762800000})
            command = run.call_args.args[0]
            self.assertEqual(command, ["/usr/bin/systemctl", "show", "--property=" +
                ",".join(server.BACKUP_PROPERTIES), "--", "nuc-offhost-backup.timer", "nuc-offhost-backup.service"])
            self.assertEqual(run.call_args.kwargs["stderr"], subprocess.DEVNULL)
            self.assertEqual(run.call_args.kwargs["env"]["TZ"], "UTC")
            self.assertEqual(run.call_args.kwargs["timeout"], 2)
            self.assertEqual(self.request("/api/backup-status", "HEAD"), (200, None))
            self.assertEqual(self.request("/api/backup-status", "POST"), (404, None))
            self.assertEqual(run.call_count, 2)

    def test_backup_unknown_fields_are_not_echoed(self):
        output = BACKUP_OUTPUT.replace(b"success", self.marker.encode()).replace(
            b"Thu 2026-11-26 07:00:00 UTC", self.marker.encode()).replace(
            b"ActiveState=active", b"ActiveState=" + self.marker.encode())
        with patch.object(server.subprocess, "run", return_value=self.backup_reply(output)):
            status, data = self.request("/api/backup-status")
        self.assertEqual(status, 200)
        self.assertTrue(data["available"])
        self.assertIsNone(data["last_run_result"])
        self.assertIsNone(data["last_trigger_ms"])
        self.assertIsNone(data["timer_state"])

    def test_backup_never_run_and_failed_run(self):
        never = BACKUP_OUTPUT.replace(b"Thu 2026-11-26 07:00:25 UTC", b"").replace(
            b"Thu 2026-11-26 07:00:00 UTC", b"n/a")
        for output, expected in ((never, None), (never.replace(b"Result=success", b"Result=exit-code"), "exit-code")):
            with self.subTest(expected=expected), patch.object(server.subprocess, "run", return_value=self.backup_reply(output)):
                _, data = self.request("/api/backup-status")
                self.assertIsNone(data["last_run_ms"])
                self.assertIsNone(data["last_trigger_ms"])
                self.assertEqual(data["last_run_result"], expected)

    def test_backup_fallbacks(self):
        for failure in (FileNotFoundError(self.marker), subprocess.TimeoutExpired(self.marker, 2),
                        self.backup_reply(returncode=1), self.backup_reply(b"\xff"),
                        self.backup_reply(BACKUP_OUTPUT.replace(b"LoadState=loaded", b"LoadState=not-found"))):
            kwargs = {"side_effect": failure} if isinstance(failure, Exception) else {"return_value": failure}
            with self.subTest(kind=type(failure).__name__), patch.object(server.subprocess, "run", **kwargs):
                status, data = self.request("/api/backup-status")
                self.assertEqual(status, 200)
                self.assertFalse(data["available"])
                self.assertTrue(all(value is None for key, value in data.items() if key != "available"))

    def doctor_reply(self, status="PASS", count=0, disk=42, npu="active"):
        report = {"status": status, "local_only": True, "mcp": False,
                  "secret": self.marker, "checks": [
                      {"check": "NUC failed units", "status": status, "detail": f"{count} failed units"},
                      {"check": "NUC disk /", "status": status, "detail": f"{disk}% used"},
                      {"check": "NUC NPU service", "status": status, "detail": npu},
                      {"check": "NUC Diffuser fleet", "status": status, "detail": self.marker},
                  ]}
        return subprocess.CompletedProcess([], {"PASS": 0, "WARN": 1, "FAIL": 2}[status],
                                           json.dumps(report).encode(), self.marker.encode())

    def test_local_doctor_projection_and_cache(self):
        with patch.object(server.subprocess, "run", side_effect=[self.doctor_reply(),
                self.doctor_reply("WARN", disk=70)]) as run, \
                patch.object(server.time, "monotonic", return_value=100) as clock:
            expected = {"available": True, "status": "PASS", "failed_units": 0,
                        "root_disk_percent": 42, "npu_service_status": "active"}
            self.assertEqual(self.request("/api/local-doctor"), (200, expected))
            run.assert_called_once_with(
                [str(Path.home() / ".local/bin/homelab-doctor"), "--local-only", "--no-mcp", "--json"],
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                env={"LC_ALL": "C", "PATH": server.os.defpath}, timeout=5, check=False)
            clock.return_value = 114.999
            self.assertEqual(self.request("/api/local-doctor"), (200, expected))
            self.assertEqual(self.request("/api/local-doctor", "HEAD"), (200, None))
            self.assertEqual(self.request("/api/local-doctor", "POST"), (404, None))
            self.assertEqual(run.call_count, 1)
            clock.return_value = 115
            self.assertEqual(self.request("/api/local-doctor"),
                             (200, dict(expected, status="WARN", root_disk_percent=70)))
            self.assertEqual(run.call_count, 2)
            self.assertEqual(self.upstream.requests, [])

    def test_local_doctor_fail_is_valid_health(self):
        with patch.object(server.subprocess, "run", return_value=self.doctor_reply("FAIL", 2, 87, "failed")):
            self.assertEqual(self.request("/api/local-doctor"), (200, {
                "available": True, "status": "FAIL", "failed_units": 2,
                "root_disk_percent": 87, "npu_service_status": "failed"}))

    def test_local_doctor_timeout_fallback_cached(self):
        with patch.object(server.subprocess, "run", side_effect=subprocess.TimeoutExpired(
                self.marker, 5, output=self.marker.encode(), stderr=self.marker.encode())) as run:
            expected = {"available": False, "status": None, "failed_units": None,
                        "root_disk_percent": None, "npu_service_status": None}
            self.assertEqual(self.request("/api/local-doctor"), (200, expected))
            self.assertEqual(self.request("/api/local-doctor"), (200, expected))
            run.assert_called_once()

    def test_local_doctor_unavailable_and_untrusted_output(self):
        for failure in (FileNotFoundError(self.marker), self.backup_reply(returncode=3),
                        self.backup_reply(b"not JSON"), self.backup_reply(b"\xff"),
                        self.backup_reply(b'[]'), self.backup_reply(b'{"status":[],"checks":[]}'),
                        self.backup_reply(b'{"status":"PASS","checks":{}}')):
            kwargs = {"side_effect": failure} if isinstance(failure, Exception) else {"return_value": failure}
            with self.subTest(kind=type(failure).__name__), patch.object(server.subprocess, "run", **kwargs):
                data = server.read_local_doctor()
                self.assertFalse(data["available"])
                self.assertTrue(all(value is None for key, value in data.items() if key != "available"))
        reply = self.doctor_reply("FAIL", self.marker, self.marker, self.marker)
        with patch.object(server.subprocess, "run", return_value=reply):
            self.assertEqual(self.request("/api/local-doctor"), (200, {
                "available": True, "status": "FAIL", "failed_units": None,
                "root_disk_percent": None, "npu_service_status": None}))

    def test_local_doctor_concurrent_requests_share_one_probe(self):
        ready = threading.Barrier(4)
        original = self.room.local_doctor

        def concurrent_read():
            ready.wait(timeout=2)
            return original()

        def slow_probe(*args, **kwargs):
            threading.Event().wait(.1)
            return self.doctor_reply()

        with patch.object(self.room, "local_doctor", side_effect=concurrent_read), \
                patch.object(server.subprocess, "run", side_effect=slow_probe) as run, \
                ThreadPoolExecutor(max_workers=4) as pool:
            replies = list(pool.map(self.request, ["/api/local-doctor"] * 4))
            self.assertEqual(replies, [(200, {"available": True, "status": "PASS", "failed_units": 0,
                "root_disk_percent": 42, "npu_service_status": "active"})] * 4)
            run.assert_called_once()

    def overview(self):
        with patch.object(server, "systemd_states", return_value=dict.fromkeys(server.SERVICES, "unknown")):
            status, data = self.request("/api/ecosystem/overview")
        self.assertEqual(status, 200)
        return data

    def test_overview_health_and_inventory_are_independent(self):
        data = self.overview()
        self.assertTrue(data["fleet"]["available"])
        self.assertEqual(data["fleet"]["totals"]["workers_total"], 0)
        expected = {"available": True, "fleet_dispatch_allowed": True,
                    "workers_total": 6, "workers_active": 5, "workers_draining": 1,
                    "workers_offline": 0, "capabilities_count": 22}
        self.assertEqual(data["fleet"]["health"], expected)
        self.assertIn(("GET", "/health", None, b""), self.upstream.requests)
        self.upstream.responses[("GET", "/v1/fleet/workers")] = (503, {})
        data = self.overview()
        self.assertFalse(data["fleet"]["available"])
        self.assertEqual(data["fleet"]["health"], expected)

    def test_health_without_reader_and_malformed_health(self):
        self.room.fleet_token_file.unlink()
        self.assertTrue(self.overview()["fleet"]["health"]["available"])
        self.upstream.responses[("GET", "/health")] = (200, {"fleet": {
            "fleet_dispatch_allowed": False, "workers_total": 0, "workers_active": True,
            "workers_draining": -1, "workers_offline": "0", "capabilities_count": self.marker}})
        health = self.overview()["fleet"]["health"]
        self.assertEqual(health, {"available": True, "fleet_dispatch_allowed": False,
            "workers_total": 0, "workers_active": None, "workers_draining": None,
            "workers_offline": None, "capabilities_count": None})
        for status, payload in ((200, {}), (200, {"fleet": []}), (503, {"detail": self.marker})):
            self.upstream.responses[("GET", "/health")] = (status, payload)
            health = self.overview()["fleet"]["health"]
            self.assertFalse(health["available"])
            self.assertTrue(all(value is None for key, value in health.items() if key != "available"))

    def test_job_detail_returns_only_safe_metadata(self):
        self.upstream.responses[("GET", "/v1/fleet/jobs/job-1")] = (200, {
            "job_id": "job-1", "capability": "render/v1", "worker_id": "worker-1", "state": "failed",
            "created_at_ms": 1000, "updated_at_ms": 2500, "error_code": "worker_unreachable",
            "input": {"prompt": self.marker}, "output": {"message": self.marker}})
        status, job = self.request("/api/ecosystem/job?job_id=job-1")
        self.assertEqual(status, 200)
        self.assertEqual(job["error_code"], "worker_unreachable")
        self.assertEqual(job["duration_ms"], 1500)
        self.assertNotIn("input", job)
        self.assertNotIn("output", job)
        self.assertEqual(self.request("/api/ecosystem/job?job_id=../other")[0], 400)
        self.assertEqual(self.request("/api/ecosystem/job?job_id=missing")[0], 404)

    def test_drain_resume_require_owner_and_confirm_upstream_state(self):
        self.upstream.responses[("GET", "/v1/fleet/workers")] = (200, {"workers": [{"worker_id": "worker-1"}]})
        path = "/api/ecosystem/card-action"
        headers = {"Content-Type": "application/json"}
        body = json.dumps({"worker_id": "worker-1", "action": "drain"})
        self.assertEqual(self.request(path, "POST", body, headers)[0], 403)
        headers.update({"X-Ecosystem-Auth": "beacon-sso", "X-Ecosystem-Role": "owner"})
        endpoint = ("POST", "/v1/fleet/workers/worker-1/drain")
        for action, expected in (("drain", "draining"), ("resume", "active")):
            body = json.dumps({"worker_id": "worker-1", "action": action})
            self.upstream.responses[endpoint] = (200, {"ok": True, "worker_id": "worker-1", "status": expected})
            status, data = self.request(path, "POST", body, headers)
            self.assertEqual(status, 200)
            self.assertEqual(data["status"], expected)
            self.assertIs(data["accepting"], action == "resume")
            self.assertEqual(json.loads(self.upstream.requests[-1][3]), {"accepting": action == "resume"})
        self.upstream.responses[endpoint] = (200, {"ok": True, "worker_id": "worker-1", "status": "draining"})
        self.assertEqual(self.request(path, "POST", body, headers)[0], 502)
        self.upstream.responses[endpoint] = (409, {"detail": self.marker})
        self.assertEqual(self.request(path, "POST", body, headers), (409, {"error": "worker_admission_conflict"}))



    def test_multi_gpu_worker_exposes_per_card_util_and_vram(self):
        raw = {
            "worker_id": "node-dual-01",
            "alive": True,
            "accepting": True,
            "status": "online",
            "last_heartbeat_age_s": 2,
            "gpu_util_pct": 0,
            "live_vram_free": 15485370368,
            "vram_total": 21474836480,
            "gpus": [
                {"name": "NVIDIA GeForce RTX 3060", "uuid": "GPU-3060", "vram_bytes": 12884901888},
                {"name": "NVIDIA GeForce RTX 2070", "uuid": "GPU-2070", "vram_bytes": 8589934592},
            ],
            "gpus_live": [
                {"uuid": "GPU-3060", "memory_free_bytes": 12543066112, "memory_total_bytes": 12884901888, "util_pct": 12},
                {"uuid": "GPU-2070", "memory_free_bytes": 2942304256, "memory_total_bytes": 8589934592, "util_pct": 74},
            ],
            "capabilities": [],
        }
        worker = server.normalize_worker(raw, 1700000000000, set())
        self.assertEqual(worker["display_name"], "Node (RTX 3060 + RTX 2070)")
        self.assertEqual(worker["gpu_util_pct"], 74)
        self.assertEqual(len(worker["gpus"]), 2)
        g0, g1 = worker["gpus"]
        self.assertEqual(g0["util_pct"], 12)
        self.assertEqual(g0["gpu_util_pct"], 12)
        self.assertEqual(g0["vram_used_bytes"], 12884901888 - 12543066112)
        self.assertEqual(g1["util_pct"], 74)
        self.assertEqual(g1["gpu_util_pct"], 74)
        self.assertEqual(g1["vram_used_bytes"], 8589934592 - 2942304256)


if __name__ == "__main__":
    unittest.main()
