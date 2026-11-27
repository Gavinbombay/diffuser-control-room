"""Ecosystem inventory, guest access management and Diffuser Fleet console proxy."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
import http.client
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
import os
from pathlib import Path
import re
import socket
import stat
import subprocess
import threading
import time
from urllib.parse import parse_qsl, unquote, urlsplit
from uuid import uuid4


UI = "/v1/fleet/ui"
API = "/api/ecosystem/"
GUEST_PASSES = API + "guest-passes"
CARD_ACTION = API + "card-action"
BACKUP_STATUS = "/api/backup-status"
LOCAL_DOCTOR = "/api/local-doctor"
LOCAL_DOCTOR_COMMAND = (str(Path.home() / ".local/bin/homelab-doctor"), "--local-only", "--no-mcp", "--json")
LOCAL_DOCTOR_TIMEOUT = 5
LOCAL_DOCTOR_TTL = 15
LOCAL_DOCTOR_EXIT = {"PASS": 0, "WARN": 1, "FAIL": 2}
PUBLIC_ENDPOINT = "https://diffuser.thaladex.app/v1/fleet"
MCP_ENDPOINT = PUBLIC_ENDPOINT + "/mcp"
LOGOUT_URL = "https://auth.thaladex.app/logout"
DEFAULT_DIFFUSER_URL = "http://127.0.0.1:5820"
DEFAULT_TOKEN_FILE = Path.home() / ".config/diffuser/control-room-ro.token"
DEFAULT_ADMIN_CONFIG = Path("/etc/diffuser/fleet-worker-nuc.json")
LIFECYCLE_CAPABILITY = "gpu.service.control/v1"
CARD_ACTIONS = frozenset(("park", "status", "start_llm", "stop_llm", "drain", "resume"))
CARD_ACTION_TIMEOUT = 180
SHELL_CSP = (
    "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; "
    "img-src 'self' data:; connect-src 'self'; frame-src 'self'; base-uri 'none'; "
    "frame-ancestors 'none'; form-action 'none'"
)
DATA_CSP = "default-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'"
FLEET_CSP = (
    "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; "
    "img-src 'self' data:; connect-src 'self'; base-uri 'none'; "
    "frame-ancestors 'self'; form-action 'none'"
)
FALLBACK_HTML = b"<!doctype html><meta charset=utf-8><title>Ecosystem Control Room</title>"
FORWARD_HEADERS = ("Authorization", "Content-Type", "Accept", "Idempotency-Key")
FLEET_TIMEOUT = 1.0
MAX_FLEET_JSON = 2 << 20
MAX_PROXY_JSON = 32 << 20
MAX_BODY = 2 << 20
MAX_DOCUMENT = 512 << 10
NAME = re.compile(r"[a-zA-Z0-9._-]{1,255}")
CAPABILITY = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]*(?:/[A-Za-z0-9][A-Za-z0-9._:-]*)*")
TOKEN_ID = re.compile(r"[A-Za-z0-9._-]+")
LESSON = re.compile(r"[a-zA-Z0-9._-]{1,252}\.md")
UUID_LESSON = re.compile(
    r"lesson-[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\.md", re.I
)
DATE = re.compile(r"\b([0-9]{4})-?([0-9]{2})-?([0-9]{2})(?=\b|T)")
DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
FILE_FLAGS = os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW

SERVICE_INFO = (
    ("uai-diffuser.service", "Diffuser Router", "GPU Fleet",
     "Routes AI and GPU jobs across local and cloud workers"),
    ("diffuser-fleet-echo.service", "Echo RTX 3060 Worker", "GPU Fleet",
     "Runs GPU jobs on the local RTX 3060"),
    ("diffuser-fleet-warp.service", "Warp RTX 2070 Worker", "GPU Fleet",
     "Runs GPU jobs on the local RTX 2070"),
    ("diffuser-fleet-a15.service", "A15 RTX 4060 Worker", "GPU Fleet",
     "Runs jobs on the gaming laptop when its idle guard allows"),
    ("diffuser-fleet-nuc-cpu.service", "NUC CPU Worker", "GPU Fleet",
     "Runs CPU jobs on the controller"),
    ("diffuser-fleet-colab.service", "Colab Ultra Worker", "GPU Fleet",
     "Provides on-demand Google Colab GPUs"),
    ("diffuser-fleet-columbus.service", "Columbus RunPod Worker", "GPU Fleet",
     "Provides on-demand RunPod GPUs"),
    ("streamline.service", "Streamline Vault & MCP", "AI & Memory",
     "Stores lessons and skills and serves Streamline tools"),
    ("npu-embed-npu.service", "Crew Memory NPU", "AI & Memory",
     "Generates embeddings for Crew Memory"),
    ("beacon.service", "Beacon Edge Proxy", "Edge & Hosting",
     "Handles public HTTPS routing to local services"),
    ("hermes-dashboard.service", "Hermes Dashboard", "Edge & Hosting",
     "Hosts the Hermes agent dashboard"),
)
SERVICES = tuple(unit for unit, *_ in SERVICE_INFO)
STATES = frozenset((
    "active", "inactive", "failed", "activating", "deactivating",
    "reloading", "refreshing", "maintenance", "unknown",
))
WORKER_NAMES = {
    "echo": ("Echo (RTX 3060 12 GB)", "Local GPU Node"),
    "warp": ("Warp (RTX 2070)", "Local GPU Node"),
    "a15": ("A15 (RTX 4060)", "Gaming Laptop (Idle-Guarded)"),
    "nuc": ("NUC (CPU)", "Controller CPU"),
    "colab": ("Colab Ultra", "Cloud Burst (Colab Ultra)"),
    "columbus": ("Columbus (RunPod)", "Cloud Burst (RunPod)"),
    "runpod": ("Columbus (RunPod)", "Cloud Burst (RunPod)"),
}
BRIDGE_INFO = {
    "diffuser_mcp": ("diffuser-fleet", "Diffuser Fleet", "Discover compute and manage Diffuser jobs."),
    "streamline_mcp": ("streamline", "Streamline Vault", "Access Streamline skills, lessons and tools."),
    "uai_explorer_mcp": ("uai-explorer", "UAI Explorer", "Explore the UAI research workspace."),
}

# Project arbitrary strings for display only. Structured API payloads are also
# filtered by field name and the overview uses an explicit allowlist.
CREDENTIAL = (
    r"rpc[_-]?(?:url|session|secret(?:[_-]?hex)?)|authorization|"
    r"(?:[a-z0-9]+[_-])*"
    r"(?:(?:(?:access|refresh|session|auth)[_-]?)?token|bearer|password|passwd|pwd|"
    r"(?:client[_-]?)?secret(?:[_-]?hex)?|api[_-]?key|"
    r"(?:private|access|signing)[_-]?key|credentials?|cookie)"
)
CREDENTIAL_FIELD = re.compile(
    rf"(?:{CREDENTIAL}|set[_-]?cookie|(?:x[_-])?auth|"
    r"client[_-]?secret|[\w-]+(?:Token|Password|Secret|Credential)|"
    r"(?:token|secret|password|credential)[_-]?(?:value|sha256|hash))", re.I
)
NON_SECRET_FIELDS = {"token_id", "token_type", "max_tokens", "prompt_tokens",
                     "completion_tokens", "total_tokens", "est_tokens"}
ASSIGNED_SECRET = re.compile(
    rf'''(?ix)(?<![\w.-])((?:{CREDENTIAL})["'`]*[ \t]*(?:=|:)[ \t]*)'''
    r'''(?:"(?:\\.|[^"\\\r\n])*"|'[^'\r\n]*'|`[^`\r\n]*`|[^\s,;)}\]"'`]+)'''
)
BLOCK_SECRET = re.compile(
    rf"(?im)^([ \t]*(?:{CREDENTIAL})[ \t]*:[ \t]*)[|>][-+]?[^\n]*"
    r"(?:\n(?:[ \t]+[^\n]*|(?=\n)))+"
)
PEM_SECRET = re.compile(
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----.*?"
    r"(?:-----END [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----|\Z)", re.S
)
AUTH_SECRET = re.compile(r"(?i)(\b(?:authorization|proxy-authorization)[`'\"]*\s*:\s*"
                         r"(?:Bearer|Basic)[ \t]+)[a-z0-9._~+/=-]+")
BEARER_SECRET = re.compile(r"(?i)\b(Bearer|Basic)[ \t]+([a-z0-9._~+/=-]{8,})(?=\W|$)")
URL_SECRET = re.compile(r"(?i)(\b[a-z][a-z0-9+.-]*://)[^\s/<>@`]+@")
KEY_SECRET = re.compile(
    r"\b(?:sk-(?:proj-|ant-)?[A-Za-z0-9_-]{16,}|sk_(?:live|test)_[A-Za-z0-9]{12,}|"
    r"gh[pousr]_[A-Za-z0-9]{16,}|github_pat_[A-Za-z0-9_]{20,}|tok_fl_[0-9a-f]{48}|"
    r"hf_[A-Za-z0-9]{16,}|xox[baprs]-[A-Za-z0-9-]{12,}|"
    r"(?:AKIA|ASIA)[A-Z0-9]{16}|eyJ[A-Za-z0-9_-]+\.eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+)\b"
)
DASHES = str.maketrans({"\u2013": "-", "\u2014": "-"})
REDACTED = "[redacted]"


@dataclass(frozen=True)
class Sources:
    streamline: Path = Path("/srv/streamline/skills")
    hermes: Path = Path.home() / ".hermes/skills"
    lessons: Path = Path("/var/lib/streamline/vault/lessons")
    bridges: Path = Path.home() / ".hermes/mcp-bridges"


def now_ms():
    return time.time_ns() // 1_000_000


def systemd_states():
    states = dict.fromkeys(SERVICES, "unknown")
    try:
        result = subprocess.run(
            ["/usr/bin/systemctl", "is-active", "--", *SERVICES],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            env={"LC_ALL": "C", "PATH": os.defpath}, timeout=2, check=False,
        )
        lines = result.stdout.decode("ascii").splitlines()
        if len(lines) == len(SERVICES):
            states.update((unit, value) for unit, value in zip(SERVICES, lines) if value in STATES)
    except (OSError, UnicodeError, subprocess.TimeoutExpired):
        pass
    return states


BACKUP_TIMER = "nuc-offhost-backup.timer"
BACKUP_SERVICE = "nuc-offhost-backup.service"
BACKUP_PROPERTIES = ("Id", "LoadState", "ActiveState", "Result", "LastTriggerUSec",
                     "NextElapseUSecRealtime", "ExecMainExitTimestamp")
BACKUP_RESULTS = frozenset(("success", "resources", "protocol", "timeout", "exit-code",
                            "signal", "core-dump", "watchdog", "start-limit-hit", "oom-kill",
                            "exec-condition", "skipped"))


def backup_timestamp(value):
    # systemctl is run in UTC. Accept only timestamps, never arbitrary unit text.
    if not re.fullmatch(r"[A-Za-z]{3} [0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}:[0-9]{2} UTC", value):
        return None
    try:
        stamp = datetime.strptime(value, "%a %Y-%m-%d %H:%M:%S UTC").replace(tzinfo=timezone.utc)
        return int(stamp.timestamp() * 1000) if stamp.year >= 1970 else None
    except (ValueError, OverflowError, OSError):
        return None


def backup_status():
    unavailable = {"available": False, "timer_state": None, "service_state": None,
                   "last_run_result": None, "last_run_ms": None,
                   "last_trigger_ms": None, "next_trigger_ms": None}
    try:
        result = subprocess.run(
            ["/usr/bin/systemctl", "show", "--property=" + ",".join(BACKUP_PROPERTIES),
             "--", BACKUP_TIMER, BACKUP_SERVICE],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            env={"LC_ALL": "C", "TZ": "UTC", "PATH": os.defpath}, timeout=2, check=False,
        )
        if result.returncode != 0 or len(result.stdout) > 16384:
            return unavailable
        units = {}
        for block in re.split(r"\n\s*\n", result.stdout.decode("ascii").strip()):
            fields = dict(line.split("=", 1) for line in block.splitlines() if "=" in line)
            if fields.get("Id") in (BACKUP_TIMER, BACKUP_SERVICE):
                units[fields["Id"]] = fields
        timer = units.get(BACKUP_TIMER, {})
        service = units.get(BACKUP_SERVICE, {})
        if any(unit.get("LoadState") != "loaded" for unit in (timer, service)):
            return unavailable
        last_run = backup_timestamp(service.get("ExecMainExitTimestamp", ""))
        outcome = service.get("Result")
        if outcome not in BACKUP_RESULTS or (outcome == "success" and last_run is None):
            outcome = None
        return {"available": True,
                "timer_state": timer.get("ActiveState") if timer.get("ActiveState") in STATES else None,
                "service_state": service.get("ActiveState") if service.get("ActiveState") in STATES else None,
                # systemd defaults Result to success even before a run has happened.
                "last_run_result": outcome,
                "last_run_ms": last_run,
                "last_trigger_ms": backup_timestamp(timer.get("LastTriggerUSec", "")),
                "next_trigger_ms": backup_timestamp(timer.get("NextElapseUSecRealtime", ""))}
    except (OSError, UnicodeError, subprocess.TimeoutExpired):
        return unavailable


def read_local_doctor():
    unavailable = {"available": False, "status": None, "failed_units": None,
                   "root_disk_percent": None, "npu_service_status": None}
    try:
        result = subprocess.run(
            list(LOCAL_DOCTOR_COMMAND), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, env={"LC_ALL": "C", "PATH": os.defpath},
            timeout=LOCAL_DOCTOR_TIMEOUT, check=False,
        )
        if result.returncode not in LOCAL_DOCTOR_EXIT.values() or len(result.stdout) > 65536:
            return unavailable
        report = json.loads(result.stdout)
        if not isinstance(report, dict):
            return unavailable
        status, checks = report.get("status"), report.get("checks")
        # WARN and FAIL are valid health reports, not subprocess failures.
        if (not isinstance(status, str) or LOCAL_DOCTOR_EXIT.get(status) != result.returncode
                or not isinstance(checks, list)):
            return unavailable
        details = {}
        for check in checks:
            if not isinstance(check, dict):
                continue
            name, detail = check.get("check"), check.get("detail")
            if name in ("NUC failed units", "NUC disk /", "NUC NPU service"):
                # Ignore ambiguous duplicates and never return arbitrary detail text.
                details[name] = detail if name not in details and isinstance(detail, str) else ""
        failed = re.fullmatch(r"([0-9]{1,7}) failed units", details.get("NUC failed units", ""))
        disk = re.fullmatch(r"([0-9]{1,4})% used", details.get("NUC disk /", ""))
        npu = details.get("NUC NPU service")
        return {"available": True, "status": status,
                "failed_units": int(failed[1]) if failed else None,
                "root_disk_percent": int(disk[1]) if disk else None,
                "npu_service_status": npu if npu in STATES else None}
    except (OSError, ValueError, RecursionError, subprocess.TimeoutExpired):
        return unavailable


def service_cards(states):
    return [
        {"unit": unit, "name": name, "category": category, "description": description,
         "status": states[unit]}
        for unit, name, category, description in SERVICE_INFO
    ]


def valid_name(name):
    return bool(NAME.fullmatch(name)) and name not in (".", "..")


@contextmanager
def directory(path, parent=None):
    fd = os.open(path, DIR_FLAGS, dir_fd=parent)
    try:
        yield fd
    finally:
        os.close(fd)


def read_regular(path, limit, parent=None):
    fd = os.open(path, FILE_FLAGS, dir_fd=parent)
    with os.fdopen(fd, "rb") as file:
        info = os.fstat(file.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > limit:
            raise OSError("Not a supported regular file")
        raw = file.read(limit + 1)
        if len(raw) > limit:
            raise OSError("File exceeds size limit")
        return raw, info.st_mtime_ns


def read_document(path, parent):
    raw, modified = read_regular(path, MAX_DOCUMENT, parent)
    return raw.decode("utf-8-sig"), modified


def load_token(path):
    try:
        raw, _ = read_regular(path, 4096)
        token = raw.decode("ascii").strip()
        if re.fullmatch(r"[A-Za-z0-9._~+/=-]+", token):
            return token
    except (OSError, UnicodeError):
        pass
    return None


def load_admin_token(path=None, fallback=None):
    # An explicit override fails closed. The worker enrollment bearer is admin.
    if path is not None:
        return load_token(path)
    try:
        raw, _ = read_regular(DEFAULT_ADMIN_CONFIG, 64 << 10)
        config = json.loads(raw)
        token = config.get("enroll_bearer") if isinstance(config, dict) else None
        if isinstance(token, str) and re.fullmatch(r"[A-Za-z0-9._~+/=-]+", token):
            return token
    except (OSError, ValueError, RecursionError):
        pass
    # Existing deployments can already use an admin token for fleet reads.
    return load_token(fallback) if fallback is not None else None


def credential_field(key):
    name = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", key).lower()
    return name not in NON_SECRET_FIELDS and bool(CREDENTIAL_FIELD.fullmatch(name))


def public_text(value, redaction_values=()):
    # Handle Markdown assignments, standard keys, auth headers and URL credentials.
    value = PEM_SECRET.sub(REDACTED, value)
    value = BLOCK_SECRET.sub(lambda match: match[1] + REDACTED, value)
    value = AUTH_SECRET.sub(lambda match: match[1] + REDACTED, value)
    value = URL_SECRET.sub(lambda match: match[1] + REDACTED + "@", value)
    value = KEY_SECRET.sub(REDACTED, value)

    def redact_bearer(match):
        candidate = match[2].rstrip(".")
        if len(candidate) < 20 and candidate.isalpha():
            return match[0]  # Preserve phrases such as "bearer required" in prose.
        return match[1] + " " + REDACTED + match[2][len(candidate):]

    def redact_assignment(match):
        label, assigned = match[1], match[0][len(match[1]):]
        if assigned.startswith(("$", "<", "[")) or assigned.upper() in ("BEARER", "BASIC"):
            return match[0]
        if assigned.startswith(("'", '"', "`")):
            return label + assigned[0] + REDACTED + assigned[0]
        return label + REDACTED

    value = ASSIGNED_SECRET.sub(redact_assignment, BEARER_SECRET.sub(redact_bearer, value))
    for secret in redaction_values:
        if secret:
            value = value.replace(secret, REDACTED)
    return value.translate(DASHES)


def redact_json(value, redaction_values):
    if isinstance(value, dict):
        return {public_text(key, redaction_values): redact_json(item, redaction_values)
                for key, item in value.items() if not credential_field(key)}
    if isinstance(value, list):
        return [redact_json(item, redaction_values) for item in value]
    if isinstance(value, str):
        # MCP embeds tool JSON inside a text content block.
        if value.lstrip().startswith(("{", "[")):
            try:
                embedded = json.loads(value)
            except (ValueError, RecursionError):
                pass
            else:
                filtered = redact_json(embedded, payload_secrets(embedded, redaction_values))
                if filtered != embedded:
                    return json.dumps(filtered, ensure_ascii=False)
                return value
        return public_text(value, redaction_values)
    return value


def json_bytes(value):
    return json.dumps(value, ensure_ascii=True, separators=(",", ":"), allow_nan=False).encode("ascii")


def yaml_scalar(value):
    value = value.strip()
    if value.startswith('"'):
        try:
            decoded, _ = json.JSONDecoder().raw_decode(value)
            return decoded
        except ValueError:
            pass
    if value.startswith("'"):
        match = re.match(r"'((?:''|[^'])*)'", value)
        if match:
            return match[1].replace("''", "'")
    return re.split(r"\s+#", value, maxsplit=1)[0].rstrip()


def yaml_tags(value):
    match = re.match(r"\[(.*)\]\s*(?:#.*)?$", value)
    if match:
        items = re.findall(r'''(?:^|,)\s*("(?:\\.|[^"\\])*"|'(?:''|[^'])*'|[^,]+)''', match[1])
        return [tag for item in items if (tag := yaml_scalar(item))]
    return [tag for item in value.split(",") if (tag := yaml_scalar(item))]


def split_frontmatter(content):
    """Read the scalar, block scalar and tag list forms used by these collections."""
    lines = content.splitlines(keepends=True)
    if not lines or lines[0].rstrip() != "---":
        return {}, content
    end = next((i for i, line in enumerate(lines[1:], 1) if line.rstrip() in ("---", "...")), None)
    if end is None:
        return {}, content

    metadata = {}
    fields = re.finditer(r"(?m)^([a-zA-Z_][\w-]*):[ \t]*(.*)(?:\n((?:[ \t]+[^\n]*\n|\n)+))?",
                         "".join(lines[1:end]).replace("\r\n", "\n"))
    for key, value, block in (match.groups() for match in fields):
        if key == "tags":
            metadata[key] = (yaml_tags(value) if value else
                             [tag for line in (block or "").splitlines()
                              if (match := re.match(r"\s*-\s+(.+)", line))
                              and (tag := yaml_scalar(match[1]))])
        elif re.fullmatch(r"[>|][-+]?(?:\s+#.*)?", value):
            sep = " " if value.startswith(">") else "\n"
            metadata[key] = sep.join(line.strip() for line in (block or "").splitlines()).strip()
        else:
            metadata[key] = yaml_scalar(value)
    return metadata, "".join(lines[end + 1:])


def human_title(name):
    acronyms = {"ai": "AI", "api": "API", "bpy": "bpy", "cli": "CLI", "gpu": "GPU",
                "gltf": "glTF", "mcp": "MCP", "pbr": "PBR", "uai": "UAI",
                "npu": "NPU", "rtx": "RTX", "3d": "3D", "threejs": "Three.js"}
    return " ".join(acronyms.get(word.lower(), word.capitalize())
                    for word in re.split(r"[-_.]+", name) if word)


def skill_category(name):
    for pattern, category in (
        (r"blender|3d|threejs|bpy|shader|gltf|render", "3D & Blender"),
        (r"video|cinema|media|audio|ffmpeg|image|composit", "Video & Media"),
        (r"gpu|diffuser|fleet|colab|runpod|cuda", "GPU & Diffuser"),
        (r"(?:^|[-_])ai(?:[-_]|$)|workflow|audit|evidence|agent|codex|streamline|skill-refiner",
         "AI Workflows & Audits"),
    ):
        if re.search(pattern, name, re.I):
            return category
    return "General"


def text_size(content):
    return {"lines": len(content.splitlines()), "est_tokens": (len(content) + 3) // 4}


def skill_documents(root):
    for base, subdirs, files, fd in os.fwalk(".", dir_fd=root, follow_symlinks=False):
        subdirs[:] = sorted(name for name in subdirs if valid_name(name) and not name.startswith("."))
        slug = os.path.basename(base)
        if "SKILL.md" not in files or not valid_name(slug):
            continue
        try:
            content, _ = read_document("SKILL.md", fd)
        except (OSError, UnicodeError):
            continue
        subdirs.clear()
        yield base, slug, content


def skill_name(slug, metadata):
    name = metadata.get("name", slug)
    return name if valid_name(name) else slug


def skill_inventory(sources, redaction_values):
    catalogs, cards = {}, {}
    for source in ("streamline", "hermes"):
        try:
            with directory(getattr(sources, source)) as fd:
                documents = sorted(skill_documents(fd), key=lambda item: (item[0].count("/"), item[0]))
        except OSError:
            catalogs[source] = {"names": [], "count": None}
            continue
        names = []
        for _, slug, raw in documents:
            content = public_text(raw, redaction_values)
            metadata, _ = split_frontmatter(content)
            name = skill_name(slug, metadata)
            clean_name = public_text(name, redaction_values)
            if clean_name != name or public_text(slug, redaction_values) != slug:
                continue
            names.append(slug)
            if name not in cards:
                cards[name] = {
                    "name": name, "title": human_title(name),
                    "description": " ".join(public_text(metadata.get("description", ""), redaction_values).split()),
                    "category": skill_category(name), "sources": [], **text_size(content),
                }
            if source not in cards[name]["sources"]:
                cards[name]["sources"].append(source)
        catalogs[source] = {"names": sorted(names), "count": len(names)}
    return sorted(cards.values(), key=lambda card: (card["name"].lower(), card["name"])), catalogs


def skill_detail(sources, name, redaction_values):
    if public_text(name, redaction_values) != name:
        return None
    for source in ("streamline", "hermes"):
        try:
            with directory(getattr(sources, source)) as root:
                try:
                    with directory(name, root) as fd:
                        content, _ = read_document("SKILL.md", fd)
                except (OSError, UnicodeError):
                    matches = []
                    for base, slug, candidate in skill_documents(root):
                        metadata, _ = split_frontmatter(candidate)
                        if name in (slug, skill_name(slug, metadata)):
                            matches.append((base.count("/"), base, candidate))
                    if not matches:
                        continue
                    content = min(matches)[2]
        except OSError:
            continue
        content = public_text(content, redaction_values)
        return {"name": name, "source": source, "content": content, **text_size(content)}
    return None


def lesson_title(metadata, body, filename):
    lines = prose_lines(body)
    heading = next((line[2:].strip() for line in lines if line.startswith("# ")), None)
    return heading or metadata.get("title") or human_title(Path(filename).stem)


def prose_lines(body):
    fence = ""
    body = re.sub(r"<!--.*?(?:-->|\Z)", "", body, flags=re.S)
    for line in body.splitlines():
        line = line.strip()
        mark = re.match(r"[`~]{3,}", line)
        if mark:
            char = mark[0][0]
            if char == fence:
                fence = ""
            elif not fence:
                fence = char
        elif not fence:
            yield line


def lesson_excerpt(body):
    paragraphs = []
    lines = []
    for raw in prose_lines(body):
        if not raw or raw.startswith("#"):
            if lines:
                paragraphs.append(" ".join(lines))
                lines = []
            continue
        line = re.sub(r"^(?:[-*+>]\s+|\d+[.)]\s+)", "", raw)
        line = re.sub(r"!\[[^]]*\]\([^)]+\)|<!--.*?-->", "", line)
        line = re.sub(r"\[([^]]+)\]\([^)]+\)", r"\1", line)
        line = re.sub(r"\*\*|__|`", "", line).strip()
        if not line or line.startswith("|") or re.match(
                r"(?i)^(?:date|project|tags|cause kind|validation state|recorded by|created at|"
                r"verified build pin|lesson id):", line):
            continue
        lines.append(line)
    if lines:
        paragraphs.append(" ".join(lines))
    prose = " ".join(paragraphs)
    sentences = re.split(r'(?<=[.!?])\s+(?=[A-Z0-9"\[])', prose, maxsplit=2)
    excerpt = " ".join(sentences[:2])
    if len(excerpt) > 320:
        excerpt = excerpt[:317].rsplit(" ", 1)[0] + "..."
    return excerpt


def lesson_date(metadata, body, filename, modified):
    stated = re.search(r"(?im)^(?:\*\*)?date:(?:\*\*)?\s*([^\r\n]+)", body)
    for value in (metadata.get("date", ""), metadata.get("created_at", ""),
                  stated[1] if stated else "", filename):
        match = DATE.search(value)
        if match:
            try:
                return datetime(*(int(part) for part in match.groups())).date().isoformat()
            except ValueError:
                pass
    return datetime.fromtimestamp(modified // 1_000_000_000, timezone.utc).date().isoformat()


def lesson_inventory(root, redaction_values):
    lessons = []
    try:
        with directory(root) as fd:
            for filename in os.listdir(fd):
                if not LESSON.fullmatch(filename) or public_text(filename, redaction_values) != filename:
                    continue
                try:
                    raw, modified = read_document(filename, fd)
                except (OSError, UnicodeError):
                    continue
                metadata, body = split_frontmatter(public_text(raw, redaction_values))
                lessons.append((modified, {
                    "file": filename, "title": public_text(lesson_title(metadata, body, filename), redaction_values),
                    "date": lesson_date(metadata, body, filename, modified),
                    "tags": [public_text(tag, redaction_values) for tag in metadata.get("tags", [])],
                    "excerpt": lesson_excerpt(body),
                    "is_named": not UUID_LESSON.fullmatch(filename),
                }))
    except OSError:
        return [], None
    lessons.sort(key=lambda item: (-item[0], item[1]["file"]))
    return [card for _, card in lessons], len(lessons)


def lesson_detail(root, filename, redaction_values):
    if public_text(filename, redaction_values) != filename:
        return None
    try:
        with directory(root) as fd:
            raw, _ = read_document(filename, fd)
    except (OSError, UnicodeError):
        return None
    content = public_text(raw, redaction_values)
    metadata, body = split_frontmatter(content)
    return {"file": filename, "title": public_text(lesson_title(metadata, body, filename), redaction_values),
            "content": content}


def bridge_inventory(root, redaction_values):
    try:
        with directory(root) as fd, os.scandir(fd) as entries:
            files = sorted(entry.name for entry in entries
                           if NAME.fullmatch(entry.name) and not entry.name.startswith(".")
                           and public_text(entry.name, redaction_values) == entry.name
                           and entry.is_file(follow_symlinks=False))
    except OSError:
        return [], None
    scripts = {}
    for filename in files:
        stem, ext = os.path.splitext(filename)
        if ext in (".py", ".sh"):
            scripts[stem] = filename  # A shell launcher wins over its Python implementation.
    bridges = []
    for stem, filename in scripts.items():
        slug = stem.replace("_", "-")
        name, title, description = BRIDGE_INFO.get(
            stem, (slug, human_title(slug), "Connect to the " + human_title(slug) + " bridge.")
        )
        q = json.dumps
        path = "/path/to/mcp-bridges/" + filename
        command, args = ("python3", [path]) if filename.endswith(".py") else (path, [])
        snippet = f"mcp_servers:\n  {q(name)}:\n    command: {q(command)}\n    args: {q(args)}\n"
        codex = f"[mcp_servers.{q(name)}]\ncommand = {q(command)}\nargs = {q(args)}\n"
        bridges.append({"name": name, "title": title, "file": filename, "description": description,
                        "snippet": snippet, "codex_snippet": codex})
    return sorted(bridges, key=lambda bridge: bridge["name"]), files


def origin(value):
    url = urlsplit(value)
    if (url.scheme not in ("http", "https") or not url.hostname or url.username is not None
            or url.path not in ("", "/") or url.query or url.fragment
            or any(ord(char) < 33 for char in value) or url.port == 0):
        raise ValueError("Expected an HTTP(S) origin")
    return url


def connection(url, timeout):
    cls = http.client.HTTPConnection if url.scheme == "http" else http.client.HTTPSConnection
    conn = cls(url.hostname, url.port, timeout=timeout)
    conn.set_debuglevel(0)
    return conn


def bounded_body(response, limit):
    if response.length is not None and response.length > limit:
        raise ValueError("Upstream response exceeds size limit")
    data = response.read(limit + 1)
    if len(data) > limit or response.length not in (None, 0):
        raise ValueError("Unsupported upstream response size")
    return data


def interrupt_socket(sock):
    try:
        sock.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass


def diffuser_json(upstream, path, token=None, method="GET", body=None, *,
                  timeout=FLEET_TIMEOUT, idempotency_key=None):
    with closing(connection(upstream, timeout)) as conn:
        watchdog = None
        try:
            conn.connect()
            # A peer sending slowly can stay under the socket inactivity timeout.
            watchdog = threading.Timer(timeout, interrupt_socket, args=(conn.sock,))
            watchdog.daemon = True
            watchdog.start()
            headers = {"Accept": "application/json"}
            if token:
                headers["Authorization"] = "Bearer " + token
            if body is not None:
                headers["Content-Type"] = "application/json"
            if idempotency_key is not None:
                headers["Idempotency-Key"] = idempotency_key
            conn.request(method, path, body=body, headers=headers)
            with conn.getresponse() as response:
                if response.status != 200 and not (method == "POST" and response.status == 201):
                    return response.status, None
                payload = json.loads(bounded_body(response, MAX_FLEET_JSON))
                return response.status, payload if isinstance(payload, dict) else None
        except (OSError, ValueError, RecursionError, http.client.HTTPException):
            return None, None
        finally:
            if watchdog:
                watchdog.cancel()


def fleet_json(upstream, endpoint, token, method="GET", body=None, *,
               timeout=FLEET_TIMEOUT, idempotency_key=None):
    return diffuser_json(upstream, "/v1/fleet/" + endpoint, token, method, body,
                         timeout=timeout, idempotency_key=idempotency_key)


def records(value):
    return (item for item in value if isinstance(item, dict)) if isinstance(value, list) else ()


def guest_scope(data):
    if not isinstance(data, dict):
        raise ValueError("expected a JSON object")
    actor = data.get("guest_name")
    project = data.get("project", "guest")
    caps = data.get("allowed_capabilities")
    days = data.get("ttl_days")
    vram = data.get("max_vram_gb", 12)
    if not isinstance(actor, str) or not re.fullmatch(r"[A-Za-z0-9._-]{1,48}", actor):
        raise ValueError("guest_name must be 1 to 48 letters, digits, dots, underscores or hyphens")
    if not isinstance(project, str) or not project.strip() or not project.isprintable():
        raise ValueError("project must be a non-empty printable string")
    if (not isinstance(caps, list) or not caps or
            any(not isinstance(cap, str) or not CAPABILITY.fullmatch(cap) for cap in caps)):
        raise ValueError("allowed_capabilities must contain one or more concrete capability names")
    if type(days) is not int or not 1 <= days <= 10:
        raise ValueError("ttl_days must be between 1 and 10")
    if type(vram) is not int or not 1 <= vram <= 128:
        raise ValueError("max_vram_gb must be between 1 and 128")
    return {"actor": actor, "project": project.strip(), "allowed_capabilities": list(dict.fromkeys(caps)),
            "max_vram_bytes": vram * 1024**3, "ttl_secs": days * 86400}


def guest_metadata(row, redaction_values):
    caps = row.get("allowed_capabilities")
    if not isinstance(caps, list):
        caps = []
    return {
        **{key: field_text(row, key, redaction_values=redaction_values) for key in ("token_id", "actor", "project")},
        "allowed_capabilities": [public_text(cap, redaction_values) for cap in caps if isinstance(cap, str)],
        **{key: number(row, key) for key in ("max_vram_bytes", "created_at_ms", "expires_at_ms")},
        "revoked": row.get("revoked") is True, "expired": row.get("expired") is True,
    }


def number(data, *keys, default=None):
    for key in keys:
        value = data.get(key)
        if type(value) is int and 0 <= value <= (1 << 64) - 1:
            return value
    return default


def percent(data, key):
    value = number(data, key)
    return value if value is not None and value <= 100 else None


def field_text(data, *keys, redaction_values, default=None):
    for key in keys:
        value = data.get(key)
        if isinstance(value, str) and value.strip() and value.isprintable():
            return public_text(value, redaction_values)
    return default


def payload_secrets(payload, known):
    """Include credential values that the upstream might repeat in display fields."""
    values = set(known)
    pending = [payload]
    while pending:
        node = pending.pop()
        if isinstance(node, dict):
            for key, value in node.items():
                if credential_field(key) and isinstance(value, str) and len(value) >= 4:
                    values.add(value)
                elif isinstance(value, (dict, list)):
                    pending.append(value)
        elif isinstance(node, list):
            pending.extend(item for item in node if isinstance(item, (dict, list)))
    return sorted(values, key=lambda value: (-len(value), value))


def normalize_capabilities(items, redaction_values):
    capabilities = {}
    for item in items:
        name = field_text(item, "capability", "name", redaction_values=redaction_values)
        if not name or REDACTED in name:
            continue
        description = item.get("description")
        capabilities.setdefault(name, {
            "name": name,
            "description": public_text(description, redaction_values) if isinstance(description, str) else "",
            "kind": field_text(item, "kind", redaction_values=redaction_values, default="unknown"),
            "timeout_secs": number(item, "timeout_secs", default=60),
        })
    return list(capabilities.values())


def capability_modality(capability):
    for prefix, badge in (
        ("infer.llm.", "LLM"), ("gen.image.", "Image"),
        ("audio.stt.", "Voice STT"), ("audio.tts.", "Voice TTS"),
        ("gen.music.", "Music"), ("render.blender.", "3D Render"),
        ("media.", "Media"), ("embed.", "Embeddings"),
        ("gpu.service.control/", "Lifecycle"),
    ):
        if capability.startswith(prefix):
            return badge
    return "Compute"


def worker_tier(data, worker_id, total):
    tier = data.get("worker_tier")
    if tier in ("local_gpu", "cloud_gpu", "cpu_fallback"):
        return tier
    if total == 0 or re.search(r"(?:^|[-_.])cpu(?:[-_.]|$)", worker_id, re.I):
        return "cpu_fallback"
    if worker_id.lower().startswith(("colab", "columbus", "runpod", "cloud")):
        return "cloud_gpu"
    if total is None and worker_id.lower().startswith("nuc"):
        return "cpu_fallback"
    return "local_gpu"


def gpu_util_value(record):
    util = percent(record, "util_pct")
    if util is None:
        util = percent(record, "gpu_util_pct")
    return util


def normalize_gpus(data, alive, redaction_values):
    cards = {}
    for item in records(data.get("gpus")):
        uuid = field_text(item, "uuid", redaction_values=redaction_values)
        if not uuid or REDACTED in uuid:
            continue
        util = gpu_util_value(item) if alive else None
        cards[uuid] = {
            "name": field_text(item, "name", redaction_values=redaction_values, default="GPU"), "uuid": uuid,
            "vram_total_bytes": number(item, "vram_total_bytes", "vram_bytes", "memory_total_bytes"),
            "vram_free_bytes": number(item, "vram_free_bytes", "memory_free_bytes") if alive else None,
            "util_pct": util,
            "gpu_util_pct": util,
        }
    if alive:
        for sample in records(data.get("gpus_live")):
            uuid = field_text(sample, "uuid", redaction_values=redaction_values)
            if not uuid or REDACTED in uuid:
                continue
            gpu = cards.setdefault(uuid, {
                "name": field_text(sample, "name", redaction_values=redaction_values, default="GPU"),
                "uuid": uuid, "vram_total_bytes": None, "vram_free_bytes": None,
                "util_pct": None, "gpu_util_pct": None,
            })
            gpu["vram_total_bytes"] = number(
                sample, "memory_total_bytes", "vram_total_bytes", default=gpu["vram_total_bytes"]
            )
            gpu["vram_free_bytes"] = number(sample, "memory_free_bytes", "vram_free_bytes")
            util = gpu_util_value(sample)
            gpu["util_pct"] = util
            gpu["gpu_util_pct"] = util
    result = []
    for gpu in cards.values():
        total = gpu.get("vram_total_bytes")
        free = gpu.get("vram_free_bytes")
        gpu["vram_used_bytes"] = max(0, total - min(free, total)) if total is not None and free is not None else None
        gpu["gpu_util_pct"] = gpu.get("util_pct")
        result.append(gpu)
    return result


def worker_gpu_util(data, gpus, alive):
    if not alive:
        return None
    per_gpu = [gpu["util_pct"] for gpu in gpus if gpu.get("util_pct") is not None]
    if len(per_gpu) > 1:
        return max(per_gpu)
    top = percent(data, "gpu_util_pct")
    if top is not None:
        return top
    return per_gpu[0] if per_gpu else None


def normalize_worker(data, stamp, redaction_values):
    worker_id = field_text(data, "worker_id", redaction_values=redaction_values)
    if not worker_id or REDACTED in worker_id:
        return None
    prefix = re.split(r"[-_.]", worker_id.lower(), maxsplit=1)[0]
    age = number(data, "last_heartbeat_age_s")
    heartbeat = number(data, "last_heartbeat_ms")
    if age is None and heartbeat is not None:
        age = max(0, stamp - heartbeat) // 1000
    reported = data.get("status")
    alive = data.get("alive")
    if type(alive) is not bool:
        alive = age <= 45 if age is not None else reported in ("active", "online") or data.get("accepting") is True
    accepting = data.get("accepting")
    if type(accepting) is not bool:
        accepting = reported in ("active", "online")
    status = field_text(data, "status", redaction_values=redaction_values)
    if status in (None, "active", "online", "offline"):
        status = "online" if alive else "offline"
    gpus = normalize_gpus(data, alive, redaction_values)
    display, role = WORKER_NAMES.get(
        prefix, (human_title(worker_id) or worker_id, "GPU Worker" if gpus else "Compute Worker")
    )
    if len(gpus) > 1:
        short = [re.sub(r"^NVIDIA\s+(?:GeForce\s+)?", "", g["name"]).strip() for g in gpus if g.get("name")]
        node_label = human_title(prefix) or display.split("(")[0].strip()
        if short:
            display = f"{node_label} ({' + '.join(short)})"
        role = f"{len(gpus)}-GPU Local Node" if worker_tier(data, worker_id, None) == "local_gpu" else f"{len(gpus)}-GPU Node"
    live = number(data, "live_vram_free_bytes", "live_vram_free") if alive else None
    if live is None and alive and gpus and all(gpu["vram_free_bytes"] is not None for gpu in gpus):
        live = sum(gpu["vram_free_bytes"] for gpu in gpus)
    total = number(data, "vram_total_bytes", "vram_total")
    if total is None and gpus:
        total = sum(gpu["vram_total_bytes"] or 0 for gpu in gpus)
    capabilities = normalize_capabilities(records(data.get("capabilities")), redaction_values)
    return {
        "worker_id": worker_id, "display_name": display, "role": role,
        "worker_tier": worker_tier(data, worker_id, total),
        "modalities": sorted({capability_modality(cap["name"]) for cap in capabilities}),
        "has_lifecycle_control": any(cap["name"] == LIFECYCLE_CAPABILITY for cap in capabilities),
        "alive": alive, "accepting": alive and accepting, "status": status,
        "last_heartbeat_age_s": age,
        "cpu_millicores": number(data, "cpu_millicores", "cpu_total", "free_cpu_millicores"),
        "ram_bytes": number(data, "ram_bytes", "ram_total", "free_ram_bytes"),
        "vram_total_bytes": total, "live_vram_free_bytes": live,
        "gpu_util_pct": worker_gpu_util(data, gpus, alive),
        "gpus": gpus, "capabilities": capabilities,
    }


def discovered_workers(payload):
    if isinstance(payload.get("workers"), list):
        return list(records(payload["workers"])), []
    if not isinstance(payload.get("capabilities"), list):
        return None, []
    workers, unassigned = {}, []
    for offer in records(payload["capabilities"]):
        worker_id = offer.get("worker_id")
        if not isinstance(worker_id, str) or not worker_id:
            unassigned.append(offer)
            continue
        worker = workers.setdefault(worker_id, {"accepting": True, **offer, "capabilities": []})
        worker["capabilities"].append(offer)
    return list(workers.values()), unassigned


def worker_feed(upstream, token):
    status, payload = fleet_json(upstream, "workers", token)
    if status in (401, 403):
        _, payload = fleet_json(upstream, "discover", token)
        if payload is not None:
            workers, offers = discovered_workers(payload)
            return workers, offers, payload
    elif payload is not None and isinstance(payload.get("workers"), list):
        return list(records(payload["workers"])), [], payload
    return None, [], None


def normalize_job(data, redaction_values):
    job_id = field_text(data, "job_id", redaction_values=redaction_values)
    if not job_id or REDACTED in job_id:
        return None
    started = number(data, "created_at_ms")
    updated = number(data, "updated_at_ms")
    duration = number(data, "duration_ms")
    if duration is None and started is not None and updated is not None:
        duration = max(0, updated - started)
    sha = field_text(data, "output_sha256", redaction_values=redaction_values)
    code = field_text(data, "error_code", redaction_values=redaction_values)
    return {
        "job_id": job_id, "capability": field_text(data, "capability", redaction_values=redaction_values),
        "worker_id": field_text(data, "worker_id", redaction_values=redaction_values),
        "state": field_text(data, "state", redaction_values=redaction_values, default="unknown"),
        "created_at_ms": started, "updated_at_ms": updated, "duration_ms": duration,
        "output_sha256": sha if sha and re.fullmatch(r"[0-9a-fA-F]{64}", sha) else None,
        "error_code": code if code and re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", code) else None,
    }


def fleet_totals(workers, free_values, jobs, offers, unassigned_gpus):
    capabilities = {cap["name"] for cap in offers}
    for worker in workers:
        capabilities.update(cap["name"] for cap in worker["capabilities"])
    states = [job["state"] for job in jobs]
    return {
        "workers_online": sum(worker["alive"] for worker in workers),
        "workers_total": len(workers),
        "gpus_total": sum(len(worker["gpus"]) for worker in workers) + len(unassigned_gpus),
        "vram_total_bytes": (sum(worker["vram_total_bytes"] or 0 for worker in workers)
                             + sum(gpu["vram_total_bytes"] or 0 for gpu in unassigned_gpus)),
        "vram_free_bytes": sum(free_values) + sum(gpu["vram_free_bytes"] or 0 for gpu in unassigned_gpus),
        "capabilities_count": len(capabilities),
        "jobs_active": sum(state in ("queued", "pending", "running") for state in states),
        "jobs_recent_succeeded": states.count("succeeded"),
        "jobs_recent_failed": sum(state in ("failed", "failed_uncertain") for state in states),
    }


FLEET_HEALTH_COUNTS = ("workers_total", "workers_active", "workers_draining",
                       "workers_offline", "capabilities_count")


def fleet_health(upstream):
    _, payload = diffuser_json(upstream, "/health")
    health = (payload or {}).get("fleet")
    if not isinstance(health, dict):
        health = {}
    allowed = health.get("fleet_dispatch_allowed")
    # Do not proxy arbitrary health fields. Missing or malformed values are unknown.
    fields = {"fleet_dispatch_allowed": allowed if type(allowed) is bool else None,
              **{key: number(health, key) for key in FLEET_HEALTH_COUNTS}}
    return {"available": any(value is not None for value in fields.values()), **fields}


def fleet_overview(upstream, token, stamp, redaction_values):
    unavailable = {"available": False, "workers": [], "jobs": []}
    if not token:
        return {**unavailable, "health": fleet_health(upstream)}
    with ThreadPoolExecutor(max_workers=3) as pool:
        health_future = pool.submit(fleet_health, upstream)
        feed = pool.submit(worker_feed, upstream, token)
        recent = pool.submit(fleet_json, upstream, "jobs?limit=25", token)
        inventory, unassigned, worker_payload = feed.result()
        _, job_payload = recent.result()
        health = health_future.result()
    if inventory is None:
        return {**unavailable, "health": health}
    redaction_values = payload_secrets([worker_payload, job_payload], redaction_values)
    workers, free_values = [], []
    for item in inventory:
        worker = normalize_worker(item, stamp, redaction_values)
        if worker is None:
            continue
        workers.append(worker)
        accounting = number(item, "vram_free", "free_vram_bytes")
        live = worker["live_vram_free_bytes"]
        if worker["alive"] and (accounting is not None or live is not None):
            free_values.append(min(value for value in (accounting, live, worker["vram_total_bytes"])
                                   if value is not None))

    jobs = [job for item in records((job_payload or {}).get("jobs"))
            if (job := normalize_job(item, redaction_values))]
    jobs.sort(key=lambda job: (job["created_at_ms"] or 0, job["job_id"]), reverse=True)
    jobs = jobs[:25]
    offers = normalize_capabilities(unassigned, redaction_values)
    assigned_uuids = {gpu["uuid"] for worker in workers for gpu in worker["gpus"]}
    devices = {}
    for offer in unassigned:
        for gpu in normalize_gpus(offer, True, redaction_values):
            if gpu["uuid"] not in assigned_uuids:
                devices.setdefault(gpu["uuid"], gpu)
    unassigned_gpus = list(devices.values())
    result = {
        "available": True, "workers": workers, "jobs": jobs, "health": health,
        "totals": fleet_totals(workers, free_values, jobs, offers, unassigned_gpus),
    }
    if unassigned:
        result["capabilities"] = offers
        result["gpus"] = unassigned_gpus
    return result


def fleet_route(path, method):
    if "//" in path or ".." in path or "\\" in path:
        return False
    if path in (UI, UI + "/"):
        return method in ("GET", "HEAD")
    if path in ("/v1/fleet/discover", "/v1/fleet/workers"):
        return method == "GET"
    if path == "/v1/fleet/jobs":
        return method in ("GET", "POST")
    if path == "/v1/fleet/mcp":
        return method == "POST"
    if method not in ("GET", "POST"):
        return False
    pattern = (r"/v1/fleet/jobs/([^/]+)" if method == "GET"
               else r"/v1/fleet/workers/([^/]+)/drain")
    match = re.fullmatch(pattern, path)
    if not match or re.search(r"%(?![0-9a-fA-F]{2})", match[1]):
        return False
    try:
        item = unquote(match[1], errors="strict")
    except UnicodeError:
        return False
    return (item != "." and ".." not in item and item.isprintable()
            and all(char not in item for char in "/\\%?#"))


def embeddable_policy(policy):
    policies = []
    for part in policy.split(","):
        directives = [item.strip() for item in part.split(";") if item.strip()]
        kept = [item for item in directives if item.split()[0].lower() != "frame-ancestors"]
        policies.append("; ".join(kept + ["frame-ancestors 'self'"]))
    return ", ".join(policies)


def one_parameter(query, key):
    try:
        pairs = parse_qsl(query, keep_blank_values=True, strict_parsing=True,
                          errors="strict", max_num_fields=1)
    except ValueError:
        return ""
    if len(pairs) == 1 and pairs[0][0] == key:
        return pairs[0][1]
    return ""


class ControlRoom(ThreadingHTTPServer):
    def __init__(self, address, diffuser_url=DEFAULT_DIFFUSER_URL, sources=Sources(),
                 fleet_token_file=None, html_path=None, fleet_admin_token_file=None):
        if address[0] != "127.0.0.1":
            raise ValueError("Control room must bind to 127.0.0.1")
        self.upstream = origin(diffuser_url)
        self.sources = sources
        self.fleet_token_file = Path(fleet_token_file) if fleet_token_file is not None else DEFAULT_TOKEN_FILE
        self.fleet_admin_token_file = (Path(fleet_admin_token_file)
                                      if fleet_admin_token_file is not None else None)
        self.html_path = Path(html_path) if html_path is not None else Path(__file__).with_name("index.html")
        self._doctor_lock = threading.Lock()
        self._doctor_cache = None
        self._doctor_expires = 0
        super().__init__(address, Handler)

    def local_doctor(self):
        # Keep the lock through refresh so concurrent requests share one probe.
        # Cache unavailable results too, avoiding a retry storm during outages.
        with self._doctor_lock:
            if self._doctor_cache is None or time.monotonic() >= self._doctor_expires:
                self._doctor_cache = read_local_doctor()
                self._doctor_expires = time.monotonic() + LOCAL_DOCTOR_TTL
            return self._doctor_cache

    def admin_token(self):
        return load_admin_token(self.fleet_admin_token_file, self.fleet_token_file)

    def handle_error(self, request, client_address):
        pass  # Avoid printing request data and upstream exceptions.

    def shell(self):
        try:
            return self.html_path.read_bytes()
        except FileNotFoundError:
            return FALLBACK_HTML

    def inventory(self, token, redaction_values, legacy=False):
        states = systemd_states()
        skills, catalogs = skill_inventory(self.sources, redaction_values)
        lessons, count = lesson_inventory(self.sources.lessons, redaction_values)
        bridges, files = bridge_inventory(self.sources.bridges, redaction_values)
        stamp = now_ms()
        if legacy:
            return {
                "services": {unit.removesuffix(".service"): status for unit, status in states.items()},
                "skills": catalogs, "vault": {"count": count, "recent": [lesson["file"] for lesson in lessons[:5]]},
                "mcp_bridges": files, "timestamp_ms": stamp,
            }
        return {
            "fleet": fleet_overview(self.upstream, token, stamp, redaction_values),
            "services": service_cards(states), "skills": skills, "lessons": lessons,
            "mcp": bridges, "timestamp_ms": stamp,
        }


class Handler(BaseHTTPRequestHandler):
    timeout = 30

    def log_message(self, format, *args):
        pass

    def begin(self, status, media, length, policy, extra=()):
        self.send_response(status)
        self.send_header("Content-Type", media)
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", policy)
        if length is not None:
            self.send_header("Content-Length", str(length))
        for name, value in extra:
            self.send_header(name, value)
        self.end_headers()

    def send_error(self, code, message=None, explain=None):
        self.close_connection = True
        self.begin(404 if code == 501 else code, "text/plain; charset=utf-8", 0, DATA_CSP)

    def send_data(self, status, media, data, policy, extra=()):
        self.begin(status, media, len(data), policy, extra)
        if self.command != "HEAD":
            self.wfile.write(data)

    def send_json(self, status, data):
        self.send_data(status, "application/json", json_bytes(data), DATA_CSP)

    def redaction_values(self, token):
        values = [token] if token else []
        reader = load_token(self.server.fleet_token_file)
        if reader:
            values.append(reader)
        admin = self.server.admin_token()
        if admin:
            values.append(admin)
        for header in self.headers.get_all("Authorization", []):
            parts = header.split()
            if len(parts) == 2:
                values.append(parts[1])
        return values

    def single_header(self, name):
        values = self.headers.get_all(name, [])
        return values[0] if len(values) == 1 else None

    def identity(self):
        # Beacon strips client identity headers and sets these on its upstream hop.
        return {"user": self.single_header("X-Ecosystem-User") or None,
                "role": self.single_header("X-Ecosystem-Role") or None,
                "sso": self.single_header("X-Ecosystem-Auth") == "beacon-sso",
                "logout_url": LOGOUT_URL}

    def guest_passes(self, token_id=None):
        admin_credential = self.server.admin_token()
        if not self.operator_authorized(admin_credential):
            return self.send_json(403, {"error": "owner_sso_required"})
        return self.manage_guest_passes(admin_credential, token_id)

    def operator_authorized(self, token):
        identity = self.identity()
        bearer = re.fullmatch(r"(?i:Bearer) +([a-zA-Z0-9._~+/=-]+)",
                              self.single_header("Authorization") or "")
        return bool((identity["sso"] and identity["role"] == "owner") or
                    (token and bearer and hmac.compare_digest(token, bearer[1])))

    def manage_guest_passes(self, token, token_id):
        if token_id is not None and (not TOKEN_ID.fullmatch(token_id) or token_id in (".", "..")):
            return self.send_json(422, {"error": "invalid_token_id"})
        # Cross-origin HTML forms cannot send application/json. Beacon's SSO cookie
        # must never authorize a simple form POST from another site.
        if (self.command == "POST" and ("Origin" in self.headers or "Content-Type" in self.headers)
                and self.headers.get_content_type() != "application/json"):
            return self.send_json(415, {"error": "application/json required"})
        body = self.read_body()
        if body is None:
            return
        if self.command == "GET":
            reply = self.guest_fleet("tokens?limit=100", token)
            if reply is None:
                return
            if not isinstance(reply.get("tokens"), list):
                return self.send_json(502, {"error": "invalid_fleet_response"})
            redaction_values = payload_secrets(reply, self.redaction_values(token))
            rows = [guest_metadata(row, redaction_values) for row in records(reply["tokens"])]
            return self.send_json(200, {"tokens": rows})
        if token_id is not None:
            reply = self.guest_fleet("tokens/" + token_id + "/revoke", token)
            if reply is None:
                return
            if reply.get("revoked") is not True or reply.get("token_id") != token_id:
                return self.send_json(502, {"error": "invalid_fleet_response"})
            return self.send_json(200, {"revoked": True, "token_id": token_id})
        return self.create_guest_pass(token, body)

    def card_action(self):
        if not self.operator_authorized(self.server.admin_token()):
            return self.send_json(403, {"error": "owner_sso_required"})
        if self.headers.get_content_type() != "application/json":
            return self.send_json(415, {"error": "application/json required"})
        body = self.read_body()
        if body is None:
            return
        try:
            data = json.loads(body)
        except (ValueError, RecursionError):
            return self.send_json(400, {"error": "invalid_json"})
        if not isinstance(data, dict):
            return self.send_json(422, {"error": "expected_json_object"})
        worker_id, action = data.get("worker_id"), data.get("action")
        if not isinstance(worker_id, str) or not valid_name(worker_id):
            return self.send_json(422, {"error": "invalid_worker_id"})
        if not isinstance(action, str) or action not in CARD_ACTIONS:
            return self.send_json(422, {"error": "invalid_action"})
        admin_credential = self.server.admin_token()
        if not admin_credential:
            return self.send_json(503, {"error": "fleet_admin_token_required"})
        status, reply = fleet_json(self.server.upstream, "workers", admin_credential)
        if status in (401, 403):
            return self.send_json(502, {"error": "fleet_admin_token_required"})
        if reply is None or not isinstance(reply.get("workers"), list):
            return self.send_json(502, {"error": "fleet_request_failed"})
        redaction_values = payload_secrets(reply, self.redaction_values(admin_credential))
        worker = next((w for w in records(reply["workers"]) if w.get("worker_id") == worker_id), None)
        if worker is None or public_text(worker_id, redaction_values) != worker_id:
            return self.send_json(404, {"error": "worker_not_found"})
        if action in ("drain", "resume"):
            accepting = action == "resume"
            endpoint = "workers/" + worker_id + "/drain"
            request = {"accepting": accepting}
            key = None
        else:
            caps = [c for c in records(worker.get("capabilities"))
                    if c.get("capability") == LIFECYCLE_CAPABILITY]
            if not caps:
                return self.send_json(409, {"error": "lifecycle_unavailable"})
            pins = {c["gpu_uuid"] for c in caps if isinstance(c.get("gpu_uuid"), str) and c["gpu_uuid"]}
            if not pins:
                pins = {g["uuid"] for g in records(worker.get("gpus"))
                        if isinstance(g.get("uuid"), str) and g["uuid"]}
            if len(pins) != 1:
                return self.send_json(409, {"error": "lifecycle_gpu_ambiguous"})
            pin = pins.pop()
            other_pins = {value for other in records(reply["workers"]) if other is not worker
                          for item in [*records(other.get("gpus")), *records(other.get("capabilities"))]
                          for value in (item.get("uuid"), item.get("gpu_uuid"))
                          if isinstance(value, str)}
            if (not pin.isprintable() or public_text(pin, redaction_values) != pin or
                    pin in other_pins):
                return self.send_json(409, {"error": "lifecycle_gpu_ambiguous"})
            endpoint = "jobs"
            request = {"capability": LIFECYCLE_CAPABILITY, "pin_gpu_uuid": pin,
                       "input": {"action": action}, "async": False,
                       "timeout_secs": CARD_ACTION_TIMEOUT - 15}
            key = "card-" + str(uuid4())
        status, reply = fleet_json(self.server.upstream, endpoint, admin_credential, "POST", json_bytes(request),
                                   timeout=CARD_ACTION_TIMEOUT, idempotency_key=key)
        if status in (401, 403):
            return self.send_json(502, {"error": "fleet_admin_token_required"})
        if action in ("drain", "resume") and status == 409:
            return self.send_json(409, {"error": "worker_admission_conflict"})
        if reply is None:
            return self.send_json(502, {"error": "card_action_failed"})
        redaction_values = payload_secrets(reply, redaction_values)
        if action in ("drain", "resume"):
            expected = "active" if accepting else "draining"
            if (reply.get("ok") is not True or reply.get("worker_id") != worker_id or
                    reply.get("status") != expected or public_text(worker_id, redaction_values) != worker_id):
                return self.send_json(502, {"error": "invalid_fleet_response"})
            return self.send_json(200, {"worker_id": worker_id, "action": action, "accepting": accepting,
                                        "status": expected,
                                        "message": "Worker resumed" if accepting else "Worker draining"})
        if (reply.get("worker_id") != worker_id or reply.get("gpu_uuid") != pin or
                reply.get("state") != "succeeded"):
            return self.send_json(502, {"error": "card_action_failed"})
        output = reply.get("output")
        if not isinstance(output, dict):
            return self.send_json(502, {"error": "invalid_fleet_response"})
        if output.get("ok") is False or output.get("success") is False:
            return self.send_json(502, {"error": "card_action_failed"})
        result = {key: field_text(output, key, redaction_values=redaction_values)
                  for key in ("active_service", "message")}
        for key in ("vram_used_mib", "vram_free_mib"):
            value = output.get(key)
            result[key] = (value if type(value) in (int, float) and
                           0 <= value <= (1 << 64) - 1 and math.isfinite(value) else None)
        return self.send_json(200, {"worker_id": worker_id, "action": action, **result})

    def guest_fleet(self, endpoint, token, body=None):
        if not token:
            return self.send_json(503, {"error": "fleet_admin_token_required"})
        status, reply = fleet_json(self.server.upstream, endpoint, token, self.command, body)
        if status in (401, 403):
            return self.send_json(502, {"error": "fleet_admin_token_required"})
        if status == 404 and endpoint.endswith("/revoke"):
            return self.send_json(404, {"error": "token_not_found"})
        if reply is None:
            return self.send_json(502, {"error": "fleet_request_failed"})
        return reply

    def create_guest_pass(self, token, body):
        try:
            data = json.loads(body)
        except (ValueError, RecursionError):
            return self.send_json(400, {"error": "invalid_json"})
        try:
            scope = guest_scope(data)
        except ValueError as exc:
            return self.send_json(422, {"error": str(exc)})
        reply = self.guest_fleet("tokens", token, json_bytes(scope))
        if reply is None:
            return
        issued = reply.get("token")
        token_id = reply.get("token_id")
        expires = number(reply, "expires_at_ms")
        if (not isinstance(issued, str) or not re.fullmatch(r"[A-Za-z0-9._~+/=-]+", issued)
                or issued == token or not isinstance(token_id, str) or not TOKEN_ID.fullmatch(token_id)
                or token_id in (".", "..", issued, token) or expires is None):
            return self.send_json(502, {"error": "invalid_fleet_response"})
        return self.send_json(200, {
            "token_id": token_id, "token": issued, "expires_at_ms": expires,
            "actor": scope["actor"], "project": scope["project"],
            "allowed_capabilities": scope["allowed_capabilities"],
            "max_vram_bytes": scope["max_vram_bytes"], "ttl_days": data["ttl_days"],
            "endpoint_url": PUBLIC_ENDPOINT, "mcp_url": MCP_ENDPOINT,
        })

    def api(self, endpoint, query):
        token = load_token(self.server.fleet_token_file)
        redaction_values = self.redaction_values(token)
        if endpoint in ("overview", "status"):
            data = self.server.inventory(token, redaction_values, legacy=endpoint == "status")
            if endpoint == "overview":
                data.update(auth=self.identity(), public_endpoint=PUBLIC_ENDPOINT, mcp_endpoint=MCP_ENDPOINT)
            return self.send_json(200, data)
        if endpoint == "job":
            job_id = one_parameter(query, "job_id")
            if not valid_name(job_id):
                return self.send_json(400, {"error": "invalid_job_id"})
            if not token:
                return self.send_json(503, {"error": "fleet_request_failed"})
            status, payload = fleet_json(self.server.upstream, "jobs/" + job_id, token)
            if payload is None:
                return self.send_json(404 if status == 404 else 502, {"error": "job_unavailable"})
            job = normalize_job(payload, payload_secrets(payload, redaction_values))
            if job is None or job["job_id"] != job_id:
                return self.send_json(502, {"error": "invalid_fleet_response"})
            return self.send_json(200, job)
        if endpoint == "skill":
            name = one_parameter(query, "name")
            if not valid_name(name):
                return self.send_json(400, {"error": "invalid_name"})
            document = skill_detail(self.server.sources, name, redaction_values)
        elif endpoint == "lesson":
            filename = one_parameter(query, "file")
            if not LESSON.fullmatch(filename):
                return self.send_json(400, {"error": "invalid_file"})
            document = lesson_detail(self.server.sources.lessons, filename, redaction_values)
        else:
            return self.send_error(404)
        if document is None:
            return self.send_json(404, {"error": "not_found"})
        return self.send_json(200, document)

    def dispatch(self):
        # The HTTP handler normalizes a leading double slash. Inspect the wire target.
        target = self.requestline.split()[1]
        if (target != self.path or not target.startswith("/") or "#" in target
                or not target.isascii() or any(ord(char) < 33 or ord(char) == 127 for char in target)):
            return self.send_error(404)
        path, _, query = target.partition("?")
        if self.command in ("GET", "HEAD") and path == "/":
            data = self.server.shell()
            return self.send_data(200, "text/html; charset=utf-8", data, SHELL_CSP)
        if path == BACKUP_STATUS and self.command in ("GET", "HEAD"):
            return self.send_json(200, backup_status())
        if path == LOCAL_DOCTOR and self.command in ("GET", "HEAD"):
            return self.send_json(200, self.server.local_doctor())
        if path == GUEST_PASSES and self.command in ("GET", "POST"):
            return self.guest_passes()
        if path == CARD_ACTION and self.command == "POST":
            return self.card_action()
        if self.command == "POST" and path.startswith(GUEST_PASSES + "/") and path.endswith("/revoke"):
            return self.guest_passes(path[len(GUEST_PASSES) + 1:-len("/revoke")])
        if self.command == "GET" and path.startswith(API):
            return self.api(path[len(API):], query)
        if fleet_route(path, self.command):
            return self.proxy(target, path)
        return self.send_error(404)

    do_GET = do_HEAD = do_POST = dispatch

    def read_body(self):
        lengths = self.headers.get_all("Content-Length", ["0"])
        if ("Transfer-Encoding" in self.headers or len(lengths) != 1
                or not re.fullmatch(r"[0-9]{1,19}", lengths[0])):
            return self.send_error(400)
        length = int(lengths[0])
        if length > MAX_BODY:
            return self.send_error(413)
        if self.command != "POST" and length:
            return self.send_error(400)
        body = self.rfile.read(length)
        if len(body) != length:
            return self.send_error(400)
        return body

    def proxy(self, target, path):
        headers = {}
        for name in FORWARD_HEADERS:
            values = self.headers.get_all(name, [])
            if len(values) > 1 or any("\r" in value or "\n" in value for value in values):
                return self.send_error(400)
            if values:
                headers[name] = values[0]
        body = self.read_body()
        if body is None:
            return
        long_call = self.command == "POST" and path in ("/v1/fleet/jobs", "/v1/fleet/mcp")
        started = False
        try:
            with closing(connection(self.server.upstream, 21690 if long_call else 30)) as conn:
                # Fetch GET metadata for UI health checks, including on GET-only deployments.
                method = "GET" if self.command == "HEAD" else self.command
                conn.putrequest(method, target, skip_accept_encoding=True)
                for name, value in headers.items():
                    conn.putheader(name, value)
                if method == "POST":
                    conn.putheader("Content-Length", len(body))
                conn.endheaders(body)
                with conn.getresponse() as response:
                    extra = []
                    if 300 <= response.status < 400:
                        if not (path == UI + "/" and response.status == 308
                                and response.getheader("Location") == UI):
                            return self.send_error(502)
                        extra.append(("Location", UI))
                    is_ui = path in (UI, UI + "/")
                    media = response.getheader("Content-Type", "application/octet-stream")
                    encoding = response.getheader("Content-Encoding")
                    policy = DATA_CSP
                    if any("\r" in value or "\n" in value for value in (media, encoding or "")):
                        return self.send_error(502)
                    mime = media.split(";")[0].strip().lower()
                    if is_ui and response.status == 200 and mime == "text/html":
                        policy = response.getheader("Content-Security-Policy") or FLEET_CSP
                        if "\r" in policy or "\n" in policy:
                            return self.send_error(502)
                        extra.append(("X-Frame-Options", "SAMEORIGIN"))
                        if encoding:
                            extra.append(("Content-Encoding", encoding))
                        started = True
                        self.begin(response.status, media, response.length, embeddable_policy(policy), extra)
                        if self.command != "HEAD":
                            while chunk := response.read1(65536):
                                self.wfile.write(chunk)
                        return
                    if mime == "application/json" or mime.endswith("+json"):
                        if encoding and encoding.lower() != "identity":
                            return self.send_error(502)
                        raw = bounded_body(response, MAX_PROXY_JSON)
                        if raw:
                            value = json.loads(raw)
                            known = self.redaction_values(load_token(self.server.fleet_token_file))
                            filtered = redact_json(value, payload_secrets(value, known))
                            data = raw if filtered == value else json_bytes(filtered)
                        else:
                            data = raw
                    else:
                        # Fleet data routes use JSON. Opaque upstream bodies are unsafe to relay.
                        data = b""
                    started = True
                    self.send_data(response.status, media, data, policy, extra)
        except (OSError, ValueError, RecursionError, http.client.HTTPException):
            if not started:
                self.send_error(502)
            self.close_connection = True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bind", default="127.0.0.1:5825", metavar="HOST:PORT")
    parser.add_argument("--diffuser-url", default=DEFAULT_DIFFUSER_URL, metavar="ORIGIN")
    parser.add_argument("--fleet-token-file", dest="reader_file", default=DEFAULT_TOKEN_FILE, type=Path, metavar="PATH")
    parser.add_argument("--fleet-admin-token-file", dest="admin_file", type=Path, metavar="PATH")
    args = parser.parse_args()
    try:
        addr = urlsplit("//" + args.bind)
        if not addr.hostname or addr.port is None or addr.netloc != args.bind or addr.username is not None:
            raise ValueError
        reader_file, admin_file = args.reader_file, args.admin_file
        server = ControlRoom((addr.hostname, addr.port), args.diffuser_url,
                             fleet_token_file=reader_file,
                             fleet_admin_token_file=admin_file)
    except (ValueError, OSError):
        parser.exit(2, "Control room configuration unavailable.\n")
    with server:
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
