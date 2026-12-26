#!/usr/bin/env python3
"""Collect and summarise the iPhone's network behaviour for an agent running in WSL.

Sources (all optional; whatever is reachable is used):
  router  the router's Mihomo controller: /logs stream (every new connection with its rule and
          policy chain) and a /connections snapshot. Sees the iPhone's traffic at home, where
          QX, Loon and Surge all hand most traffic to the router, but only what enters the
          core: ShellCrash lets Chinese domains and IPs bypass it.
  loon    Loon's local HTTP MCP server (Loon 3.5.5+): on-demand read-only status, memory, DNS,
          rule stats/simulation, tunnel logs and (when Retain Request Records is enabled)
          time-windowed request stats, routing, failures and rejects. Reached over the LAN;
          no background polling is used.
  surge   Surge's HTTP API (surge/netdiag-api.example.sgmodule, frozen): per-request rule, policy,
          notes (DNS, rule evaluation, errors) and timing, plus DNS cache and events. Reached
          over the LAN, or over the USB cable (SURGE_API_USB, a usbmux port forward) on cellular.

Usage:
  netdiag.py record                             run the recorder in the foreground (systemd runs this)
  netdiag.py install-service                    install and start the systemd user service
  netdiag.py status                             recorder, source and device reachability
  netdiag.py collect [--since 15m]              write a session directory and print a Markdown report
  netdiag.py get surge|router|loon TARGET       read-only API GET or allowlisted Loon MCP tool call

Config: ~/.config/ios-netdiag/env (KEY=VALUE, mode 600): ROUTER_API, ROUTER_SECRET,
LOON_MCP_URL, LOON_MCP_TOKEN, SURGE_API, SURGE_KEY, DEVICE_IPS (comma separated); optional
PYMOBILEDEVICE3 (path to the binary) and SURGE_API_USB (e.g. http://127.0.0.1:16171) for the
USB forward service; optional ROUTER_SSH (ssh host alias), DEVICE_MACS (fixed MACs, same order
as DEVICE_IPS) and ROUTER_LAN_IF (default br-lan) to attribute the devices' IPv6 sources.
Records: ~/.local/state/ios-netdiag. Records hold browsing history; they stay on this machine
and never go into the repo.
"""
from __future__ import annotations

import argparse
import hashlib
import ipaddress
import json
import os
import re
import selectors
import shutil
import stat
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path

CONFIG = Path(os.environ.get("NETDIAG_CONFIG", Path.home() / ".config/ios-netdiag/env"))
STATE = Path(os.environ.get("NETDIAG_STATE", Path.home() / ".local/state/ios-netdiag"))
RETAIN_DAYS = 7
SURGE_POLL = 2
SURGE_FAST_POLL = 0.5  # for 30 s after a burst: /v1/requests/recent only keeps 50 requests
SURGE_RETRY = 30
SERVICE = "ios-netdiag.service"
USB_SERVICE = "ios-netdiag-usb.service"
USBMUX = "127.0.0.1:27015"  # Windows Apple Devices usbmuxd, reachable from WSL (mirrored)

ROUTER_LINE = re.compile(
    r"^\[(?P<net>TCP|UDP)\] (?P<src>[0-9a-fA-F.:\[\]]+):(?P<sport>\d+)(?:\([^)]*\))? --> "
    r"(?P<host>.+?):(?P<port>\d+) (?:match (?P<rule>.+?) using (?P<policy>.+)|"
    r"doesn't match any rule using (?P<fallback>.+))$"
)
# Surge writes the SSID into SUBNET rule text and notes ("SUBNET SSID:Home Wi-Fi (module name)").
# The name may contain spaces, so it runs to a comma, a closing parenthesis, the " (" before a
# module name, or the end of the line. Loon tunnel logs record "Net Environment:<SSID> IP:<ip>".
SSID = re.compile(r"""SSID:(?:"[^"]*"|'[^']*'|.+?)(?=,|\)| \(|\n|$)""")
LOON_NET_ENV = re.compile(r"(Net Environment:)(.*?)(?=\s+IP:|\n|$)")
LOON_LOG_LINE = re.compile(
    r"^(?P<ts>\d{4}/\d{2}/\d{2} \d{2}:\d{2}:\d{2})(?::(?P<ms>\d{3}))?\s+"
    r"\[(?P<level>Error|Warn|Warning)\](?P<rest>.*)$"
)
SRC = re.compile(r"(\S+):\d+(?:\([^)]*\))? --> ")
PROBLEM = re.compile(r"error|fail|timeout|timed out|refused|reset|unreachable|reject|denied", re.I)

# Strict read-only Loon MCP allowlist: excludes all write/toggle tools, all active probes or
# benchmarks (benchmark_*, dns_query, dns_benchmark, script_run, request_curl), capture reads,
# and tools that return raw subscriptions/SSID definitions/headers/cookies (profile_get,
# policy_get, request_get/trace).
LOON_READONLY_TOOLS = frozenset({
    "loon_status",
    "loon_memory",
    "loon_mode_status",
    "loon_dns_status",
    "loon_dns_cache_list",
    "loon_mitm_status",
    "loon_rewrite_status",
    "loon_script_status",
    "loon_capture_status",
    "loon_request_status",
    "loon_log_level_get",
    "loon_log_list",
    "loon_log_get",
    "loon_rule_stats",
    "loon_rule_list",
    "loon_rule_info",
    "loon_rule_search",
    "loon_rule_explain",
    "loon_rule_match",
    "loon_rule_match_batch",
    "loon_policy_list",
    "loon_node_filter_list",
    "loon_node_filter_get",
    "loon_chain_list",
    "loon_profile_list",
    "loon_general_get",
    "loon_request_list",
    "loon_request_stats",
    "loon_request_top",
    "loon_request_routing",
    "loon_request_analyze",
    "loon_request_diagnose",
})
LOON_MCP_PROTOCOL_VERSION = "2025-03-26"
LOON_MCP_MAX_BYTES = 2 * 1024 * 1024


def mask(text) -> str:
    """Hide the home SSID; apply before any truncation so no part of the name survives."""
    out = SSID.sub("SSID:<home>", str(text))
    return LOON_NET_ENV.sub(r"\1<home>", out)


def config_secrets(cfg: dict[str, str]) -> list[str]:
    return [cfg.get(key, "") for key in ("ROUTER_SECRET", "SURGE_KEY", "LOON_MCP_TOKEN") if cfg.get(key)]


def redact_text(text, secrets=()) -> str:
    out = mask(text)
    for secret in secrets:
        if secret:
            out = out.replace(secret, "<key>")
    return out


def source_ip(payload: str) -> str | None:
    """The connection's source address in a Mihomo log line (the side before "-->")."""
    m = SRC.search(payload)
    return m[1].strip("[]") if m else None


def load_config() -> dict[str, str]:
    cfg: dict[str, str] = {}
    if CONFIG.exists():
        flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_CLOEXEC", 0)
        fd = os.open(CONFIG, flags)
        try:
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode):
                raise PermissionError(f"{CONFIG} must be a regular file")
            if hasattr(os, "getuid") and st.st_uid != os.getuid():
                raise PermissionError(f"{CONFIG} must be owned by the current user")
            mode = stat.S_IMODE(st.st_mode)
            if mode & 0o077:
                raise PermissionError(
                    f"{CONFIG} permissions {oct(mode)} are too open; run chmod 600 {CONFIG}"
                )
        except Exception:
            os.close(fd)
            raise
        with os.fdopen(fd, "r", encoding="utf-8") as handle:
            content = handle.read()
        for line in content.splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                key, value = line.split("=", 1)
                cfg[key.strip()] = value.strip().strip("\"'")
    return cfg


def validate_pymobiledevice3(raw: str) -> str:
    if (
        not raw
        or any(ch.isspace() or ord(ch) < 32 or ch in "%$\\'\";" for ch in raw)
    ):
        raise ValueError(
            "PYMOBILEDEVICE3 must be an absolute path without whitespace, control characters or systemd syntax characters (% $ \\ ' \" ;)"
        )
    if not Path(raw).is_absolute():
        raise ValueError("PYMOBILEDEVICE3 must be an absolute path")
    if not os.path.isfile(raw) or not os.access(raw, os.X_OK):
        raise ValueError(f"PYMOBILEDEVICE3 is not an executable file: {raw}")
    return raw


def device_ips(cfg: dict[str, str]) -> list[str]:
    return [ip.strip() for ip in cfg.get("DEVICE_IPS", "").split(",") if ip.strip()]


def now() -> datetime:
    return datetime.now().astimezone()


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Refuse 3xx redirects so Authorization / Mcp-Session-Id headers are never forwarded."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(req.full_url, code, f"redirect refused ({msg})", headers, fp)


def api_open(request, timeout, allow_redirects: bool = True):
    # Both finite GETs and the router log stream must bypass environment proxies.
    handlers = [urllib.request.ProxyHandler({})]
    if not allow_redirects:
        handlers.append(_NoRedirect())
    opener = urllib.request.build_opener(*handlers)
    return opener.open(request, timeout=timeout)


def http_get(url: str, headers: dict[str, str], timeout: float = 8):
    req = urllib.request.Request(url, headers=headers)
    with api_open(req, timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def validate_key(key: str, name: str) -> str:
    if (len(key) < 24 or len(set(key)) < 8 or
            re.search(r'example|placeholder|replace|set.your.secret|your.?key', key, re.I)):
        raise ValueError(f"{name} must be a random key of at least 24 characters; placeholder/weak keys are refused")
    return key


def redact_json(value, secrets=()):
    if isinstance(value, str):
        text = mask(value)
        for secret in secrets:
            if secret:
                text = text.replace(secret, '<key>')
        return text
    if isinstance(value, list):
        return [redact_json(item, secrets) for item in value]
    if isinstance(value, dict):
        return {redact_json(key, secrets): redact_json(item, secrets) for key, item in value.items()}
    return value


def router_headers(cfg):
    if cfg.get("ROUTER_SECRET"):
        validate_key(cfg["ROUTER_SECRET"], "ROUTER_SECRET")
    return {"Authorization": f"Bearer {cfg['ROUTER_SECRET']}"} if cfg.get("ROUTER_SECRET") else {}


def surge_headers(cfg):
    validate_key(cfg.get("SURGE_KEY", ""), "SURGE_KEY")
    return {"X-Key": cfg["SURGE_KEY"]} if cfg.get("SURGE_KEY") else {}


def loon_headers(cfg):
    token = validate_key(cfg.get("LOON_MCP_TOKEN", ""), "LOON_MCP_TOKEN")
    return {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json, text/event-stream",
        "Content-Type": "application/json",
    }


class LoonMCPError(RuntimeError):
    """Error returned by the Loon MCP server (JSON-RPC error or tool isError)."""

    def __init__(self, message: str, code: int | None = None):
        super().__init__(message)
        self.code = code


def _check_no_resolve(obj: dict, label: str) -> None:
    for key, val in obj.items():
        if isinstance(key, str) and key.lower() == "resolve":
            if key != "resolve" or val is not False:
                raise ValueError(f"{label} only allows resolve=false (or omitted) in read-only netdiag mode")


def validate_loon_call(tool: str, arguments: dict | None = None) -> dict:
    """Validate a Loon MCP call against the read-only, zero-active-probe contract."""
    if tool not in LOON_READONLY_TOOLS:
        raise ValueError(f"Loon MCP tool {tool!r} is not in the read-only allowlist")
    if arguments is None:
        return {}
    if not isinstance(arguments, dict):
        raise ValueError("Loon MCP tool arguments must be a JSON object")
    if tool == "loon_rule_match":
        _check_no_resolve(arguments, "loon_rule_match")
    if tool == "loon_rule_match_batch":
        _check_no_resolve(arguments, "loon_rule_match_batch")
        reqs = arguments.get("requests")
        if not isinstance(reqs, list) or not all(isinstance(r, dict) for r in reqs):
            raise ValueError("loon_rule_match_batch requires requests to be a JSON array of objects")
        for item in reqs:
            _check_no_resolve(item, "loon_rule_match_batch")
    return arguments


def _rpc_id_matches(actual, expected: int) -> bool:
    """Strict JSON-RPC integer id match (rejects bool since True == 1 in Python)."""
    return type(actual) is int and actual == expected


def _decode_sse_event(data_lines: list[str]) -> dict | None:
    payload = "\n".join(data_lines).strip()
    if not payload:
        return None
    try:
        msg = json.loads(payload)
    except ValueError:
        return None
    return msg if isinstance(msg, dict) else None


def parse_mcp_response(body: bytes, content_type: str, expected_id: int | None = None) -> dict:
    """Parse an MCP Streamable HTTP response (either application/json or text/event-stream)."""
    text = body.decode("utf-8")
    ctype = (content_type or "").lower()
    if "text/event-stream" in ctype or (not text.lstrip().startswith("{") and "data:" in text):
        messages: list[dict] = []
        data_lines: list[str] = []
        for raw_line in text.splitlines():
            line = raw_line.rstrip("\r")
            if not line:
                if data_lines:
                    msg = _decode_sse_event(data_lines)
                    data_lines = []
                    if msg is not None:
                        messages.append(msg)
                continue
            if line.startswith("data:"):
                data_lines.append(line[5:].lstrip(" "))
        if data_lines:
            msg = _decode_sse_event(data_lines)
            if msg is not None:
                messages.append(msg)
        if expected_id is not None:
            for msg in messages:
                if _rpc_id_matches(msg.get("id"), expected_id):
                    return msg
            raise LoonMCPError(f"no SSE response matching JSON-RPC id {expected_id}")
        for msg in reversed(messages):
            if "result" in msg or "error" in msg:
                return msg
        raise LoonMCPError("empty or unparseable SSE response from Loon MCP")
    if not text.strip():
        return {}
    parsed = json.loads(text)
    if not isinstance(parsed, dict):
        raise LoonMCPError("Loon MCP returned a non-object JSON-RPC response")
    if expected_id is not None and not _rpc_id_matches(parsed.get("id"), expected_id):
        raise LoonMCPError(f"JSON-RPC id mismatch: expected {expected_id}, got {parsed.get('id')!r}")
    return parsed


def _read_sse_stream(resp, expected_id: int | None, limit: int = LOON_MCP_MAX_BYTES) -> dict:
    """Read an SSE HTTP response incrementally and return as soon as the matching event arrives."""
    total = 0
    data_lines: list[str] = []
    last_msg: dict | None = None

    def flush() -> dict | None:
        nonlocal last_msg
        if not data_lines:
            return None
        msg = _decode_sse_event(data_lines)
        data_lines.clear()
        if msg is None:
            return None
        if expected_id is not None:
            return msg if _rpc_id_matches(msg.get("id"), expected_id) else None
        if "result" in msg or "error" in msg:
            last_msg = msg
            return msg
        return None

    while True:
        raw = resp.readline(limit - total + 1)
        if not raw:
            break
        total += len(raw)
        if total > limit:
            raise LoonMCPError(f"Loon MCP SSE response exceeded {limit} bytes")
        line = raw.decode("utf-8").rstrip("\r\n")
        if not line:
            matched = flush()
            if matched is not None:
                return matched
            continue
        if line.startswith("data:"):
            data_lines.append(line[5:].lstrip(" "))
    matched = flush()
    if matched is not None:
        return matched
    if expected_id is not None:
        raise LoonMCPError(f"no SSE response matching JSON-RPC id {expected_id}")
    if last_msg is not None:
        return last_msg
    raise LoonMCPError("empty or unparseable SSE response from Loon MCP")


def unwrap_mcp_tool_result(msg: dict):
    """Extract the decoded tool payload from a JSON-RPC tools/call response."""
    if "error" in msg and msg["error"] is not None:
        err = msg["error"]
        if isinstance(err, dict):
            raise LoonMCPError(str(err.get("message") or err), code=err.get("code"))
        raise LoonMCPError(str(err))
    result = msg.get("result")
    if not isinstance(result, dict):
        raise LoonMCPError("missing result in Loon MCP tools/call response")
    texts = [
        item.get("text", "")
        for item in (result.get("content") or [])
        if isinstance(item, dict) and item.get("type") == "text" and isinstance(item.get("text"), str)
    ]
    combined = "\n".join(texts).strip()
    if result.get("isError"):
        raise LoonMCPError(combined or "Loon MCP tool returned an error")
    if combined:
        try:
            return json.loads(combined)
        except ValueError:
            return {"text": combined}
    if "structuredContent" in result:
        return result["structuredContent"]
    return result


class LoonMCPClient:
    """Minimal stdlib Streamable HTTP MCP client for read-only Loon diagnostics."""

    def __init__(self, cfg: dict[str, str]):
        url = (cfg.get("LOON_MCP_URL") or "").strip()
        if not url:
            raise RuntimeError("LOON_MCP_URL not configured")
        self.url = url
        self.base_headers = loon_headers(cfg)
        self.session_id: str | None = None
        self._initialized = False
        self._req_id = 0

    def _next_id(self) -> int:
        self._req_id += 1
        return self._req_id

    def _post(self, payload: dict, timeout: float = 8, expect_id: int | None = None) -> dict:
        headers = dict(self.base_headers)
        if self.session_id:
            headers["Mcp-Session-Id"] = self.session_id
        req = urllib.request.Request(
            self.url,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        with api_open(req, timeout, allow_redirects=False) as resp:
            sid = resp.headers.get("Mcp-Session-Id")
            if sid:
                self.session_id = sid
            ctype = resp.headers.get("Content-Type", "")
            if "text/event-stream" in ctype.lower() and hasattr(resp, "readline"):
                return _read_sse_stream(resp, expect_id)
            body = resp.read(LOON_MCP_MAX_BYTES + 1)
            if len(body) > LOON_MCP_MAX_BYTES:
                raise LoonMCPError(f"Loon MCP response exceeded {LOON_MCP_MAX_BYTES} bytes")
        if not body or not body.strip():
            return {}
        return parse_mcp_response(body, ctype, expected_id=expect_id)

    def initialize(self, timeout: float = 8) -> None:
        if self._initialized:
            return
        req_id = self._next_id()
        resp = self._post(
            {
                "jsonrpc": "2.0",
                "id": req_id,
                "method": "initialize",
                "params": {
                    "protocolVersion": LOON_MCP_PROTOCOL_VERSION,
                    "capabilities": {},
                    "clientInfo": {"name": "proxy-config-netdiag", "version": "1.0"},
                },
            },
            timeout=timeout,
            expect_id=req_id,
        )
        if "error" in resp and resp["error"] is not None:
            err = resp["error"]
            msg = err.get("message") if isinstance(err, dict) else str(err)
            raise LoonMCPError(f"MCP initialize failed: {msg}", code=err.get("code") if isinstance(err, dict) else None)
        result = resp.get("result")
        proto = result.get("protocolVersion") if isinstance(result, dict) else None
        if not isinstance(proto, str) or not proto.strip():
            raise LoonMCPError("MCP initialize returned invalid result or missing protocolVersion")
        try:
            self._post({"jsonrpc": "2.0", "method": "notifications/initialized"}, timeout=timeout)
        except urllib.error.HTTPError as exc:
            # Only tolerate servers that do not expose notification-only POST handling.
            if exc.code not in (404, 405):
                raise
        self._initialized = True

    def call(self, tool: str, arguments: dict | None = None, timeout: float = 8):
        clean_args = validate_loon_call(tool, arguments)
        self.initialize(timeout=timeout)
        req_id = self._next_id()
        resp = self._post(
            {
                "jsonrpc": "2.0",
                "id": req_id,
                "method": "tools/call",
                "params": {"name": tool, "arguments": clean_args},
            },
            timeout=timeout,
            expect_id=req_id,
        )
        return unwrap_mcp_tool_result(resp)


def loon_call(cfg: dict[str, str], tool: str, arguments: dict | None = None, timeout: float = 8):
    return LoonMCPClient(cfg).call(tool, arguments, timeout=timeout)


_surge_last: list[str] = []


def api_get(cfg, source: str, path: str, timeout: float = 8):
    if source == "router":
        return http_get(cfg["ROUTER_API"].rstrip("/") + path, router_headers(cfg), timeout)
    bases = [cfg[k].rstrip("/") for k in ("SURGE_API", "SURGE_API_USB") if cfg.get(k)]
    bases.sort(key=lambda b: b not in _surge_last)  # the route that worked last time first
    error: Exception = RuntimeError("SURGE_API not configured")
    headers = surge_headers(cfg)
    for base in bases:
        try:
            data = http_get(base + path, headers, timeout)
        except urllib.error.HTTPError as exc:
            if exc.code in (401, 403):
                raise
            error = exc
            continue
        except Exception as exc:  # noqa: BLE001 - try the next route
            error = exc
            continue
        _surge_last[:] = [base]
        return data
    raise error


def surge_route(cfg) -> str:
    if _surge_last and cfg.get("SURGE_API_USB") and _surge_last[0] == cfg["SURGE_API_USB"].rstrip("/"):
        return "USB"
    return "LAN"


# ---------------------------------------------------------------- recorder

class Writer:
    """Append JSON lines to records/<date>/<name>.jsonl, one file per day."""

    def __init__(self, name: str):
        self.name = name
        self.lock = threading.Lock()

    def write(self, obj: dict) -> None:
        t = now()
        obj = {"t": t.isoformat(timespec="milliseconds"), **obj}
        day = STATE / "records" / t.strftime("%Y-%m-%d")
        with self.lock:
            day.mkdir(parents=True, exist_ok=True)
            with open(day / f"{self.name}.jsonl", "a", encoding="utf-8") as f:
                f.write(json.dumps(obj, ensure_ascii=False) + "\n")


def record_router(cfg, ips: list[str], out: Writer, status: Writer, tracker: "V6Tracker | None" = None) -> None:
    url = cfg["ROUTER_API"].rstrip("/") + "/logs?level=info"
    while True:
        try:
            req = urllib.request.Request(url, headers=router_headers(cfg))
            with api_open(req, 300) as resp:
                status.write({"source": "router", "state": "up"})
                for raw in resp:
                    try:
                        event = json.loads(raw)
                    except ValueError:
                        continue
                    payload = event.get("payload", "")
                    src = source_ip(payload)
                    if src in ips:
                        out.write({"level": event.get("type"), "payload": payload})
                    elif tracker and src and ":" in src:
                        observed = now()
                        label, version = tracker.classify(src, observed)
                        if label:
                            out.write({"t": observed.isoformat(timespec="milliseconds"), "level": event.get("type"),
                                       "payload": payload, "v6": label, "v6map": version})
        except Exception as exc:  # noqa: BLE001 - keep recording through any failure
            status.write({"source": "router", "state": "down", "error": str(exc)[:200]})
        time.sleep(5)


# ---------------------------------------------------------------- IPv6 attribution
#
# The iPhone also reaches Mihomo from temporary IPv6 addresses that DEVICE_IPS cannot list. With
# ROUTER_SSH and DEVICE_MACS set, the recorder reads the router's DHCP leases and IPv6 neighbour
# table, and attributes an IPv6 source to a device only while that address belongs to the device's
# fixed MAC. The recorder is the only writer of STATE/v6map.json (latest state) and of
# records/<date>/v6map.jsonl (one event per attempt); collect and status only read them, and all
# three judge an address with the same attribute().

V6_REFRESH = 30            # seconds between refreshes
V6_TRIGGER_GAP = 10        # earliest refresh after the previous attempt when an unknown source appears
V6_CURRENT = 90            # "current" only this long after the last successful refresh
V6_GRACE = 600             # an address stays attributable this long after it was last seen
V6_HOLD = timedelta(days=RETAIN_DAYS)  # how long a conflicted address is remembered
V6_STALE = 90              # an event describes the state for at most this long (timeline)
V6_SSH_TIMEOUT = 15        # whole ssh call, remote command included
V6_OUTPUT_LIMIT = 256 * 1024
V6_UNKNOWN_CAP = 512
V6_NEIGH_STATES = {"REACHABLE", "STALE", "DELAY", "PROBE", "PERMANENT"}
SSH_BIN = "ssh"
SSH_ALIAS = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,62}")
LAN_IF = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,14}")
MAC = re.compile(r"[0-9a-f]{2}(?::[0-9a-f]{2}){5}")


def v6_config(cfg: dict[str, str]) -> tuple[dict | None, str | None]:
    """(config, None) when enabled, (None, None) when not configured, (None, error) when invalid."""
    ssh, macs = cfg.get("ROUTER_SSH", "").strip(), cfg.get("DEVICE_MACS", "").strip()
    if not ssh and not macs:
        return None, None
    if not ssh or not macs:
        return None, "ROUTER_SSH and DEVICE_MACS must be set together"
    if not SSH_ALIAS.fullmatch(ssh):
        return None, "ROUTER_SSH must be a plain ssh host alias"
    lan_if = cfg.get("ROUTER_LAN_IF", "br-lan").strip()
    if not LAN_IF.fullmatch(lan_if):
        return None, "ROUTER_LAN_IF must be an interface name"
    ips = device_ips(cfg)
    mac_list = [m.strip().lower() for m in macs.split(",") if m.strip()]
    if len(ips) != len(mac_list):
        return None, f"DEVICE_IPS has {len(ips)} entries but DEVICE_MACS has {len(mac_list)}"
    for ip in ips:
        try:
            ipaddress.IPv4Address(ip)
        except ValueError:
            return None, "DEVICE_IPS entries must be IPv4 addresses"
    if any(not MAC.fullmatch(m) for m in mac_list):
        return None, "DEVICE_MACS entries must look like aa:bb:cc:dd:ee:ff"
    if len(set(ips)) != len(ips) or len(set(mac_list)) != len(mac_list):
        return None, "DEVICE_IPS and DEVICE_MACS must not repeat"
    devices = list(zip(ips, mac_list))
    fp = hashlib.sha256(json.dumps([ssh, lan_if, devices]).encode()).hexdigest()[:16]
    return {"ssh": ssh, "lan_if": lan_if, "devices": devices, "fp": fp}, None


def run_bounded(argv: list[str], timeout: float = V6_SSH_TIMEOUT, limit: int = V6_OUTPUT_LIMIT):
    """Run argv with one deadline over reading and exiting, and a cap on stdout+stderr together.

    Returns (returncode, stdout, stderr, failure, pid); failure is None, "timeout" or
    "output-too-large". The child is killed and reaped on every failure path."""
    deadline = time.monotonic() + timeout
    proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    out_fd, err_fd = proc.stdout.fileno(), proc.stderr.fileno()
    chunks: dict[int, list[bytes]] = {out_fd: [], err_fd: []}
    total, failure = 0, None
    sel = selectors.DefaultSelector()
    try:
        for fd in chunks:
            sel.register(fd, selectors.EVENT_READ)
        while sel.get_map() and failure is None:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                failure = "timeout"
                break
            for key, _ in sel.select(remaining):
                data = os.read(key.fd, min(65536, limit - total + 1))
                if not data:
                    sel.unregister(key.fd)
                    continue
                chunks[key.fd].append(data)
                total += len(data)
                if total > limit:
                    failure = "output-too-large"
                    break
        if failure is None:
            try:
                proc.wait(timeout=max(0.0, deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                failure = "timeout"
    finally:
        sel.close()
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)
        proc.stdout.close()
        proc.stderr.close()
    return proc.returncode, b"".join(chunks[out_fd]), b"".join(chunks[err_fd]), failure, proc.pid


def norm6(addr: str) -> str | None:
    try:
        ip = ipaddress.ip_address(addr.strip("[]"))
    except ValueError:
        return None
    return str(ip) if ip.version == 6 else None


LEASES_END, NEIGH_END = "@@netdiag-leases-end@@", "@@netdiag-neigh-end@@"
NEIGH_ALL_STATES = V6_NEIGH_STATES | {"FAILED", "INCOMPLETE", "NOARP", "NONE"}


class V6ParseError(ValueError):
    pass


def v6_remote_command(lan_if: str) -> str:
    # Every step must succeed (&&) and each table ends with its own marker, so a failed or cut-off
    # read can never look like an empty table. echo before a marker: the file may lack a final newline.
    return (f"cat /tmp/dhcp.leases && echo && echo {LEASES_END} && "
            f"ip -6 neigh show dev {lan_if} && echo {NEIGH_END}")


def parse_router_tables(text: str, lan_if: str) -> tuple[dict[str, str], dict[str, set[str]]]:
    """leases {ipv4: mac} and neighbours {ipv6: {macs}} from v6_remote_command's output.

    Raises V6ParseError unless both tables are complete (each marker exactly once, in order,
    nothing after the last) and every line has a known shape; empty tables are valid. Only
    usable neighbour entries count: on lan_if, with an lladdr, in a live state, and a global or
    unique-local address (link-local addresses are outside this attribution). An IPv4 address
    leased to two different MACs maps to "conflict", which never matches a device."""
    lines = text.split("\n")
    if lines.count(LEASES_END) != 1 or lines.count(NEIGH_END) != 1:
        raise V6ParseError("table markers missing or repeated (truncated output?)")
    i, j = lines.index(LEASES_END), lines.index(NEIGH_END)
    if j < i or any(x.strip() for x in lines[j + 1:]):
        raise V6ParseError("unexpected output order or trailing data")
    leases: dict[str, str] = {}
    for line in lines[:i]:
        parts = line.split()
        if not parts or (parts[0] == "duid" and len(parts) == 2):
            continue
        if len(parts) != 5 or not parts[0].isdigit():
            raise V6ParseError(f"unrecognised lease line ({len(parts)} fields)")
        try:
            ip = ipaddress.ip_address(parts[2])
        except ValueError:
            raise V6ParseError("lease line without an IP address") from None
        if ip.version == 6:
            continue  # DHCPv6 lease: carries an IAID, not a MAC
        mac = parts[1].lower()
        if not MAC.fullmatch(mac):
            raise V6ParseError("IPv4 lease line without a MAC")
        leases[str(ip)] = mac if leases.get(str(ip), mac) == mac else "conflict"
    neigh: dict[str, set[str]] = defaultdict(set)
    for line in lines[i + 1:j]:
        parts = line.split()
        if not parts:
            continue
        rest, dev, mac = parts[1:], lan_if, None
        if rest[:1] == ["dev"] and len(rest) >= 2:
            dev, rest = rest[1], rest[2:]
        if rest[:1] == ["lladdr"] and len(rest) >= 2:
            mac, rest = rest[1].lower(), rest[2:]
        rest = [t for t in rest if t not in ("router", "proxy")]
        if len(rest) != 1 or rest[0] not in NEIGH_ALL_STATES or norm6(parts[0]) is None \
                or (mac is not None and not MAC.fullmatch(mac)):
            raise V6ParseError("unrecognised neighbour line")
        addr = norm6(parts[0])
        if dev == lan_if and mac and rest[0] in V6_NEIGH_STATES and not ipaddress.ip_address(addr).is_link_local:
            neigh[addr].add(mac)
    return leases, dict(neigh)


def _iso(t: datetime | None) -> str | None:
    return t.isoformat(timespec="microseconds") if t else None


def _dt(text: str | None) -> datetime | None:
    return datetime.fromisoformat(text) if text else None


def v6_new_state(conf: dict, session: str, at: datetime, reason: str) -> dict:
    return {"schema": 1, "version": 0, "config_fp": conf["fp"], "session": session, "session_refreshed": False,
            "last_attempt_at": _iso(at), "last_success_at": None, "ok": False, "failure_reason": reason,
            "identity": {ip: "pending" for ip, _ in conf["devices"]}, "addrs": {}, "reset": reason}


def v6_expire(state: dict, at: datetime) -> list[str]:
    """Drop active addresses past expires_at and conflict holds past hold_until."""
    gone = []
    for addr, e in list(state["addrs"].items()):
        limit = e["hold_until"] if e["state"] == "hold" else e["expires_at"]
        if at > _dt(limit):
            del state["addrs"][addr]
            gone.append(addr)
    return gone


def _aware(text) -> datetime:
    t = datetime.fromisoformat(text) if isinstance(text, str) else None
    if t is None or t.tzinfo is None:
        raise ValueError("time must be an ISO string with a UTC offset")
    return t


def v6_validate(state, conf: dict) -> str | None:
    """None when state is a well-formed snapshot for conf; otherwise what is wrong with it."""
    try:
        if not isinstance(state, dict) or state.get("schema") != 1 or isinstance(state.get("schema"), bool):
            return "not a schema-1 object"
        if not isinstance(state.get("config_fp"), str) or state["config_fp"] != conf["fp"]:
            return "made with a different IPv6 config"
        if not isinstance(state.get("version"), int) or isinstance(state["version"], bool) or state["version"] < 0:
            return "bad version"
        for key in ("session_refreshed", "ok"):
            if not isinstance(state.get(key), bool):
                return f"bad {key}"
        if not isinstance(state.get("session"), str) or not isinstance(state.get("failure_reason"), (str, type(None))) \
                or not isinstance(state.get("reset"), (str, type(None))):
            return "bad session, failure_reason or reset"
        _aware(state.get("last_attempt_at"))
        if state.get("last_success_at") is not None:
            _aware(state["last_success_at"])
        ips = {ip for ip, _ in conf["devices"]}
        identity = state.get("identity")
        if not isinstance(identity, dict) or set(identity) != ips or \
                any(not isinstance(v, str) or v not in ("ok", "mismatch", "no-lease", "pending")
                    for v in identity.values()):
            return "bad identity"
        addrs = state.get("addrs")
        if not isinstance(addrs, dict):
            return "addrs is not an object"
        for addr, e in addrs.items():
            if norm6(addr) != addr or not isinstance(e, dict) or not isinstance(e.get("device"), str) \
                    or e["device"] not in ips:
                return "bad address entry"
            if not isinstance(e.get("state"), str) or e["state"] not in ("active", "hold") \
                    or not isinstance(e.get("present"), bool):
                return "bad address state"
            if not isinstance(e.get("clean_count"), int) or isinstance(e["clean_count"], bool) or e["clean_count"] < 0:
                return "bad clean_count"
            for key in ("first_seen", "last_seen", "expires_at"):
                _aware(e.get(key))
            if e["state"] == "hold" or e.get("hold_until") is not None:
                _aware(e.get("hold_until"))   # required for a hold; an active entry keeps None or a past one
        others = state.get("others", [])
        if not isinstance(others, list) or any(not isinstance(a, str) or norm6(a) != a for a in others):
            return "bad others"
    except ValueError as exc:
        return f"bad time ({exc})"
    return None


def v6_load(path: Path, conf: dict, session: str, at: datetime) -> dict:
    """State for a new recorder session: the saved one when it matches this config, else empty.

    Either way the session starts unrefreshed (ok=false, pending-first-refresh), so nothing is
    "current" until this session's first successful refresh. Conflict holds and their progress
    survive a restart."""
    try:
        saved = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return v6_new_state(conf, session, at, "pending-first-refresh (no saved state)")
    except (OSError, ValueError):
        return v6_new_state(conf, session, at, "pending-first-refresh (saved state unreadable, reset)")
    problem = v6_validate(saved, conf)
    if problem == "made with a different IPv6 config":
        return v6_new_state(conf, session, at, "pending-first-refresh (config changed, reset)")
    if problem:
        return v6_new_state(conf, session, at, f"pending-first-refresh (saved state invalid: {problem}, reset)")
    saved.update(session=session, session_refreshed=False, ok=False, last_attempt_at=_iso(at),
                 failure_reason="pending-first-refresh", reset=None)
    v6_expire(saved, at)
    return saved


def v6_apply_success(state: dict, conf: dict, leases: dict, neigh: dict, at: datetime) -> dict:
    """Fold one successful router read into state. Returns a summary for the event."""
    changes = {"added": 0, "revoked": 0, "conflicts": 0, "restored": 0}
    targets = {mac: ip for ip, mac in conf["devices"]}
    identity = {}
    for ip, mac in conf["devices"]:
        lease = leases.get(ip)
        identity[ip] = "ok" if lease == mac else ("no-lease" if lease is None else "mismatch")
    for e in state["addrs"].values():
        e["present"] = False
    for addr, e in list(state["addrs"].items()):
        macs = neigh.get(addr, set())
        clean = identity[e["device"]] == "ok" and macs == {conf_mac(conf, e["device"])}
        if e["state"] == "hold":
            e["clean_count"] = e["clean_count"] + 1 if clean else 0
            e["present"] = clean
            if e["clean_count"] >= 2:
                e.update(state="active", last_seen=_iso(at), expires_at=_iso(at + timedelta(seconds=V6_GRACE)))
                changes["restored"] += 1
            continue
        if identity[e["device"]] != "ok":
            del state["addrs"][addr]          # identity changed: revoke at once, no grace
            changes["revoked"] += 1
        elif macs and not clean:
            e.update(state="hold", clean_count=0, hold_until=_iso(at + V6_HOLD))
            changes["conflicts"] += 1
        elif clean:
            e.update(last_seen=_iso(at), expires_at=_iso(at + timedelta(seconds=V6_GRACE)), present=True)
    previous_others = set(state.get("others", []))
    for addr, macs in neigh.items():
        if addr in state["addrs"]:
            continue
        mine = [targets[m] for m in macs if m in targets]
        if not mine:
            continue
        ip = mine[0]
        entry = {"device": ip, "first_seen": _iso(at), "last_seen": _iso(at),
                 "expires_at": _iso(at + timedelta(seconds=V6_GRACE)), "hold_until": None,
                 "state": "active", "clean_count": 0, "present": True}
        if len(macs) > 1 or len(mine) > 1 or addr in previous_others:
            # Shared, or belonged to another device last time: hold until two clean reads in a row.
            entry.update(state="hold", hold_until=_iso(at + V6_HOLD), present=False,
                         clean_count=1 if (macs == {conf_mac(conf, ip)} and identity[ip] == "ok") else 0)
            changes["conflicts"] += 1
        elif identity[ip] != "ok":
            continue
        else:
            changes["added"] += 1
        state["addrs"][addr] = entry
    v6_expire(state, at)
    state["others"] = sorted(a for a, macs in neigh.items() if not macs & set(targets))
    state.update(version=state["version"] + 1, last_attempt_at=_iso(at), last_success_at=_iso(at), ok=True,
                 failure_reason=None, session_refreshed=True, identity=identity, reset=None)
    return changes


def conf_mac(conf: dict, ip: str) -> str:
    return dict(conf["devices"])[ip]


def v6_apply_failure(state: dict, reason: str, at: datetime) -> None:
    """A failed attempt never extends an address: only the attempt fields change."""
    v6_expire(state, at)
    state.update(version=state["version"] + 1, last_attempt_at=_iso(at), ok=False, failure_reason=reason)


def attribute(state: dict | None, addr: str, at: datetime) -> tuple[str | None, str | None]:
    """(label, device) for an IPv6 source at time `at`; label is None, "current" or "grace".

    current: the last attempt succeeded in this recorder session, the address was in that read,
    and it was at most V6_CURRENT seconds ago. grace: still before expires_at otherwise (a failed
    or pending attempt makes every address grace at once). Holds and devices whose identity is
    not ok are never attributed."""
    key = norm6(addr) if state else None
    e = state["addrs"].get(key) if key else None
    if not e or e["state"] != "active" or state["identity"].get(e["device"]) != "ok":
        return None, None
    if at > _dt(e["expires_at"]):
        return None, None
    last = _dt(state.get("last_success_at"))
    if (state.get("ok") and state.get("session_refreshed") and e.get("present") and last
            and (at - last).total_seconds() <= V6_CURRENT):
        return "current", e["device"]
    return "grace", e["device"]


def v6_status(state: dict) -> str:
    """Timeline status of one attempt: ok only when the read worked and every identity is ok."""
    if not state.get("ok"):
        return f"failed: {state.get('failure_reason')}"
    bad = [f"{ip} {v}" for ip, v in sorted(state["identity"].items()) if v != "ok"]
    return f"identity: {', '.join(bad)}" if bad else "ok"


def v6_incomplete(state: dict, conf: dict, at: datetime) -> list[str]:
    """Why a usable snapshot (see v6_snapshot) is not complete right now (empty list: it is).

    A failed or stale refresh still leaves the snapshot usable within the grace rules."""
    reasons = []
    if not state.get("ok"):
        reasons.append(f"last attempt failed: {state.get('failure_reason')}")
    last_attempt, last_success = _dt(state.get("last_attempt_at")), _dt(state.get("last_success_at"))
    if not last_attempt or (at - last_attempt).total_seconds() > V6_STALE:
        reasons.append("recorder is not refreshing")
    if not last_success or (at - last_success).total_seconds() > V6_CURRENT:
        reasons.append("no successful refresh in the last 90 s")
    reasons += [f"device {ip} identity {v}" for ip, v in sorted(state["identity"].items()) if v != "ok"]
    return reasons


def v6_read_state() -> dict | None:
    """The raw saved snapshot, unchecked; readers use v6_snapshot."""
    try:
        state = json.loads((STATE / "v6map.json").read_text(encoding="utf-8"))
        return state if isinstance(state, dict) else None
    except (OSError, ValueError):
        return None


def v6_snapshot(conf: dict, at: datetime) -> tuple[dict | None, list[str]]:
    """(usable snapshot or None, INCOMPLETE reasons) for collect and status.

    A missing, unreadable, malformed or other-config snapshot is never used: callers fall back
    to IPv4 only. A usable one may still be incomplete (failed or stale refresh, identity)."""
    path = STATE / "v6map.json"
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None, ["no IPv6 attribution snapshot (recorder not run with ROUTER_SSH/DEVICE_MACS); IPv4 only"]
    except (OSError, ValueError) as exc:
        return None, [f"IPv6 attribution snapshot unreadable ({type(exc).__name__}); IPv4 only"]
    problem = v6_validate(state, conf)
    if problem:
        return None, [f"IPv6 attribution snapshot not used: {problem}; IPv4 only until the recorder refreshes"]
    return state, v6_incomplete(state, conf, at)


def v6_write_state(state: dict) -> None:
    path = STATE / "v6map.json"
    tmp = path.with_name(f".v6map.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


class V6Tracker:
    """Recorder side: refreshes the attribution table and classifies IPv6 sources."""

    def __init__(self, conf: dict, status: "Writer", events: "Writer"):
        self.conf, self.status, self.events = conf, status, events
        self.lock = threading.Lock()
        self.wake = threading.Event()
        at = now()
        self.state = v6_load(STATE / "v6map.json", conf, at.isoformat(timespec="milliseconds"), at)
        self.unknown: dict[str, int] = {}
        self.counts = {"other_dropped": 0, "unknown_dropped": 0, "overflow": 0}
        self.up: bool | None = None
        self.last_attempt = 0.0
        self._persist(at, {"kind": "start", "lost_counts": "in-memory counts of the previous session are lost"})

    def classify(self, src: str, at: datetime) -> tuple[str | None, int | None]:
        with self.lock:
            state = self.state
            label, _device = attribute(state, src, at)
            if label:
                return label, state["version"]
            addr = norm6(src)
            if addr is None:
                return None, None
            if addr in set(state.get("others", [])):
                self.counts["other_dropped"] += 1
            elif addr in self.unknown or len(self.unknown) < V6_UNKNOWN_CAP:
                self.unknown[addr] = self.unknown.get(addr, 0) + 1
                self.wake.set()
            else:
                self.counts["overflow"] += 1
        return None, None

    def refresh_once(self) -> None:
        argv = [SSH_BIN, "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", self.conf["ssh"],
                v6_remote_command(self.conf["lan_if"])]
        at_mono = time.monotonic()
        try:
            rc, out, err, failure, _pid = run_bounded(argv)
            reason = failure or (f"exit-{rc}: {err.decode(errors='replace')[:200].strip()}" if rc else None)
            parsed = None if reason else parse_router_tables(out.decode(errors="replace"), self.conf["lan_if"])
        except V6ParseError as exc:
            reason, parsed = f"parse: {exc}", None
        except Exception as exc:  # noqa: BLE001 - a failed read is a failed attempt, not a dead thread
            reason, parsed = f"error: {type(exc).__name__}: {str(exc)[:160]}", None
        at = now()
        with self.lock:
            state = json.loads(json.dumps(self.state))  # work on a copy; swap under the lock
            unknown, self.unknown = self.unknown, {}
            counts, self.counts = self.counts, {k: 0 for k in self.counts}
        if parsed is not None:
            changes = v6_apply_success(state, self.conf, *parsed, at)
            missed = sum(n for a, n in unknown.items() if attribute(state, a, at)[0])
            extra = {"kind": "attempt", **changes, "missed_before_attribution": missed,
                     "unknown_dropped": sum(unknown.values()) - missed + counts["unknown_dropped"],
                     "other_dropped": counts["other_dropped"], "overflow": counts["overflow"]}
        else:
            v6_apply_failure(state, reason, at)
            extra = {"kind": "attempt", "unknown_dropped": sum(unknown.values()) + counts["unknown_dropped"],
                     "other_dropped": counts["other_dropped"], "overflow": counts["overflow"]}
        with self.lock:
            self.state = state
        self.last_attempt = at_mono
        self._persist(at, extra)
        up = parsed is not None
        if up != self.up:
            self.status.write({"source": "ipv6", "state": "up" if up else "down",
                               **({} if up else {"error": state["failure_reason"]})})
            self.up = up

    def _persist(self, at: datetime, extra: dict) -> None:
        state = self.state
        v6_write_state(state)
        active = [e for e in state["addrs"].values() if e["state"] == "active"]
        self.events.write({"t": _iso(at), "version": state["version"], "status": v6_status(state),
                           "ok": state["ok"], "failure_reason": state["failure_reason"],
                           "identity": state["identity"], "addresses": len(active),
                           "holds": len(state["addrs"]) - len(active), **extra,
                           **({"reset": state["reset"]} if state.get("reset") else {})})

    def run(self) -> None:
        while True:
            self.refresh_once()
            deadline = time.monotonic() + V6_REFRESH
            while time.monotonic() < deadline:
                self.wake.wait(max(0.0, deadline - time.monotonic()))
                if self.wake.is_set():
                    early = self.last_attempt + V6_TRIGGER_GAP - time.monotonic()
                    if early > 0:
                        time.sleep(min(early, max(0.0, deadline - time.monotonic())))
                    self.wake.clear()
                    break


def read_v6_events(first_day, last_day) -> list[dict]:
    rows = []
    day = first_day
    while day <= last_day:
        path = STATE / "records" / day.isoformat() / "v6map.jsonl"
        if path.exists():
            for line in path.read_text(encoding="utf-8").splitlines():
                try:
                    row = json.loads(line)
                    row["_t"] = datetime.fromisoformat(row["t"])
                except (ValueError, KeyError, TypeError):
                    continue
                rows.append(row)
        day += timedelta(days=1)
    return sorted(rows, key=lambda r: r["_t"])


def v6_timeline(start: datetime, end: datetime) -> tuple[list[tuple[datetime, datetime, str]], list[dict]]:
    """Attribution status over [start, end] as (from, to, status) segments, and the window's events.

    Uses the last event before start (looked up across days, within retention) as the anchor.
    Each event describes the state from its time until the next event or V6_STALE seconds,
    whichever is first; whatever no event describes is "unknown (no refresh observed)"."""
    events = read_v6_events((start - timedelta(days=RETAIN_DAYS)).date(), end.date())
    before = [e for e in events if e["_t"] < start]
    inside = [e for e in events if start <= e["_t"] <= end]
    points = before[-1:] + inside
    segments: list[tuple[datetime, datetime, str]] = []
    cursor = start
    for i, e in enumerate(points):
        nxt = points[i + 1]["_t"] if i + 1 < len(points) else None
        lo = max(e["_t"], start)
        hi = min(x for x in (nxt, e["_t"] + timedelta(seconds=V6_STALE), end) if x is not None)
        if hi <= cursor:
            continue
        if lo > cursor:
            segments.append((cursor, lo, "unknown (no refresh observed)"))
        segments.append((max(lo, cursor), hi, e.get("status") or "unknown (event without status)"))
        cursor = hi
    if cursor < end:
        segments.append((cursor, end, "unknown (no refresh observed)"))
    merged: list[tuple[datetime, datetime, str]] = []
    for seg in segments:
        if merged and merged[-1][2] == seg[2] and merged[-1][1] == seg[0]:
            merged[-1] = (merged[-1][0], seg[1], seg[2])
        else:
            merged.append(seg)
    return merged, inside


def v6_sources(cfg: dict, start: datetime, end: datetime) -> list[str]:
    """Sources lines about IPv6 attribution for a collect window."""
    conf, error = v6_config(cfg)
    if error:
        return [f"INCOMPLETE: IPv6 attribution config error: {error}"]
    if not conf:
        return ["IPv6: not attributed (IPv4/explicit DEVICE_IPS only)"]
    segments, inside = v6_timeline(start, end)
    lines = []
    bad = [s for s in segments if s[2] != "ok"]
    for lo, hi, status in bad:
        lines.append(f"INCOMPLETE: IPv6 attribution {status} {lo:%m-%d %H:%M:%S}–{hi:%H:%M:%S}")
    if not bad:
        lines.append("IPv6 attribution: ok throughout the window")
    totals = {k: sum(e.get(k, 0) or 0 for e in inside)
              for k in ("missed_before_attribution", "unknown_dropped", "other_dropped", "overflow")}
    lines.append("IPv6 unattributed lines dropped (lower bounds; 0 does not prove nothing was missed): "
                 + ", ".join(f"{k} {v}" for k, v in totals.items()))
    return lines


def request_id(req: dict) -> tuple:
    """Surge numbers requests per tunnel session, so an id alone may repeat after a restart."""
    return (req.get("id"), req.get("startDate"))


def surge_key(req: dict) -> tuple:
    return (req.get("completed"), req.get("failed"), req.get("status"))


def burst_check(newest: int, ids: list) -> tuple[int, bool, bool]:
    """Track the newest request id. Returns (newest, burst, reset).

    Ids only grow within one tunnel session and /v1/requests/recent always holds the newest
    requests, so a newest id lower than the last poll's means Surge began numbering again
    (reset). A burst is a gap after the last newest id or more than 25 new requests."""
    ids = [i for i in ids if isinstance(i, int)]
    if not ids:
        return newest, False, False
    reset = max(ids) < newest
    if reset:
        newest = 0
    fresh = [i for i in ids if i > newest]
    burst = bool(newest and fresh and (min(fresh) > newest + 1 or len(fresh) > 25))
    return max(newest, *ids), burst, reset


def record_surge(cfg, out: Writer, status: Writer) -> None:
    seen: dict = {}
    up = None
    newest = 0
    fast_until = 0.0
    session = ""  # recorder's own label for one run of Surge request numbering
    while True:
        try:
            data = api_get(cfg, "surge", "/v1/requests/recent", timeout=5)
        except Exception as exc:  # noqa: BLE001
            if up is not False:
                status.write({"source": "surge", "state": "down", "error": str(exc)[:200]})
            up = False
            time.sleep(SURGE_RETRY)
            continue
        if up != surge_route(cfg):
            status.write({"source": "surge", "state": "up", "route": surge_route(cfg)})
        newest, burst, reset = burst_check(newest, [r.get("id") for r in data.get("requests", [])])
        if reset or up is None or up is False:
            # Numbering began again, or the API was away and may have restarted: never compare
            # ids across this point.
            session = now().isoformat(timespec="milliseconds")
            newest, burst, _ = burst_check(0, [r.get("id") for r in data.get("requests", [])])
        up = surge_route(cfg)
        if burst:
            fast_until = time.monotonic() + 30
        for req in data.get("requests", []):
            rid = request_id(req)
            key = surge_key(req)
            if seen.get(rid) != key:
                seen[rid] = key
                out.write({"session": session, "request": req})
        if len(seen) > 20000:
            for rid in list(seen)[:10000]:
                del seen[rid]
        time.sleep(SURGE_FAST_POLL if time.monotonic() < fast_until else SURGE_POLL)


def prune() -> None:
    cutoff = (now() - timedelta(days=RETAIN_DAYS)).strftime("%Y-%m-%d")
    for kind in ("records", "sessions"):
        base = STATE / kind
        if base.is_dir():
            for d in base.iterdir():
                if d.name[:10] < cutoff:
                    shutil.rmtree(d, ignore_errors=True)


def cmd_record(_args) -> int:
    cfg = load_config()
    if cfg.get("SURGE_API") or cfg.get("SURGE_API_USB"):
        surge_headers(cfg)
    if cfg.get("ROUTER_API"):
        router_headers(cfg)
    STATE.mkdir(parents=True, exist_ok=True)
    os.chmod(STATE, 0o700)
    status = Writer("recorder")
    status.write({"source": "recorder", "state": "start", "devices": device_ips(cfg)})
    threads = []
    tracker = None
    if cfg.get("ROUTER_API") and device_ips(cfg):
        conf, error = v6_config(cfg)
        if error:
            # IPv6 attribution is optional: report the bad config and keep recording IPv4.
            status.write({"source": "ipv6", "state": "config-error", "error": error})
        elif conf:
            try:
                tracker = V6Tracker(conf, status, Writer("v6map"))
                threads.append(threading.Thread(name="ipv6", target=tracker.run, daemon=True))
            except Exception as exc:  # noqa: BLE001 - reported, and IPv4 recording goes on
                tracker = None
                status.write({"source": "ipv6", "state": "down", "error": f"start failed: {str(exc)[:200]}"})
        threads.append(threading.Thread(
            name="router", target=record_router, args=(cfg, device_ips(cfg), Writer("router"), status, tracker),
            daemon=True))
    if cfg.get("SURGE_API") or cfg.get("SURGE_API_USB"):
        threads.append(threading.Thread(
            name="surge", target=record_surge, args=(cfg, Writer("surge"), status), daemon=True))
    if not threads:
        print(f"nothing to record; configure {CONFIG}", file=sys.stderr)
        return 1
    for t in threads:
        t.start()
    next_prune = 0.0
    while True:
        if time.monotonic() >= next_prune:
            prune()
            next_prune = time.monotonic() + 3600
        for thread in threads:
            thread.join(timeout=1)
            if not thread.is_alive():
                status.write({"source": "recorder", "state": "failed", "worker": thread.name})
                raise RuntimeError(f"{thread.name} recorder worker exited; service must restart")


def cmd_install_service(_args) -> int:
    cfg = load_config()
    usb = re.fullmatch(r"https?://127\.0\.0\.1:(\d+)/?", cfg.get("SURGE_API_USB", ""))
    pymobiledevice3 = validate_pymobiledevice3(cfg["PYMOBILEDEVICE3"]) if (cfg.get("PYMOBILEDEVICE3") and usb) else None
    unit = Path.home() / ".config/systemd/user" / SERVICE
    unit.parent.mkdir(parents=True, exist_ok=True)
    unit.write_text(
        "[Unit]\nDescription=iPhone network diagnostics recorder (proxy-config scripts/netdiag.py)\n"
        "After=network-online.target\n\n[Service]\n"
        f"ExecStart={sys.executable} {Path(__file__).resolve()} record\n"
        "Restart=always\nRestartSec=10\n\n[Install]\nWantedBy=default.target\n"
    )
    units = [SERVICE]
    if pymobiledevice3 and usb:
        # Forward a local port to Surge's API port on the iPhone through the USB cable.
        (unit.parent / USB_SERVICE).write_text(
            "[Unit]\nDescription=USB forward to Surge's HTTP API on the iPhone (proxy-config netdiag)\n\n"
            f"[Service]\nEnvironment=PYMOBILEDEVICE3_USBMUX={USBMUX}\n"
            f"ExecStart={pymobiledevice3} usbmux forward {usb[1]} 6171\n"
            "Restart=always\nRestartSec=30\n\n[Install]\nWantedBy=default.target\n"
        )
        units.append(USB_SERVICE)
    subprocess.run(["systemctl", "--user", "daemon-reload"], check=True)
    for name in units:
        subprocess.run(["systemctl", "--user", "enable", name], check=True)
        subprocess.run(["systemctl", "--user", "restart", name], check=True)
        print(f"installed {unit.parent / name}")
    return 0


# ---------------------------------------------------------------- reading records

def parse_since(text: str) -> timedelta:
    m = re.fullmatch(r"(\d+)([smhd])", text)
    if not m:
        raise argparse.ArgumentTypeError("use e.g. 90s, 15m, 2h, 1d")
    return timedelta(**{{"s": "seconds", "m": "minutes", "h": "hours", "d": "days"}[m[2]]: int(m[1])})


def read_records(name: str, start: datetime, end: datetime) -> list[dict]:
    rows = []
    day = start.date()
    while day <= end.date():
        path = STATE / "records" / day.isoformat() / f"{name}.jsonl"
        if path.exists():
            for line in path.read_text(encoding="utf-8").splitlines():
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if start <= datetime.fromisoformat(row["t"]) <= end:
                    rows.append(row)
        day += timedelta(days=1)
    return rows


def parse_router(payload: str) -> dict | None:
    m = ROUTER_LINE.match(payload)
    if not m:
        return None
    d = m.groupdict()
    d["policy"] = d.get("policy") or d.get("fallback")
    return d


def surge_time(req: dict) -> str:
    ts = req.get("startDate") or req.get("time")
    if isinstance(ts, (int, float)):
        return datetime.fromtimestamp(ts).astimezone().strftime("%H:%M:%S")
    return str(ts or "")


def surge_host(req: dict) -> str:
    return str(req.get("remoteHost") or req.get("URL") or req.get("remoteAddress") or "?")


def surge_problems(req: dict) -> list[str]:
    """Failures other than an intended REJECT (those are listed separately)."""
    if req.get("rejected"):
        return []
    issues = []
    if req.get("failed"):
        issues.append("failed")
    status = str(req.get("status") or "")
    if status and status.lower() not in {"completed", "active", "complete"}:
        issues.append(f"status={status}")
    for note in req.get("notes") or []:
        if PROBLEM.search(str(note)):
            issues.append(mask(note)[:240])
    for rec in req.get("timingRecords") or []:
        if isinstance(rec.get("durationInMillisecond"), (int, float)) and rec["durationInMillisecond"] > 3000:
            issues.append(f"slow {rec.get('name')}: {rec['durationInMillisecond']:.0f} ms")
        elif isinstance(rec.get("duration"), (int, float)) and rec["duration"] > 3:
            issues.append(f"slow {rec.get('name')}: {rec['duration'] * 1000:.0f} ms")
    return issues


def merge_surge(rows: list[dict], live: list[dict], start: datetime, end: datetime) -> tuple[list[dict], int]:
    """Latest record of each request that started in the window, from recorder rows and a fresh
    /v1/requests/recent. A request belongs to the window by its startDate (by the time it was
    recorded only when Surge gave no startDate). Requests that started earlier but were still
    updated in the window are only counted, never listed as new ones."""
    lo, hi = start.timestamp(), end.timestamp()
    latest: dict = {}
    seen_at: dict = {}
    session: dict = {}
    for row in rows:
        req = row["request"]
        latest[request_id(req)] = req
        seen_at.setdefault(request_id(req), datetime.fromisoformat(row["t"]).timestamp())
        if row.get("session"):
            session.setdefault(request_id(req), row["session"])
    for req in live:
        latest[request_id(req)] = req
        seen_at.setdefault(request_id(req), hi)
    inside, earlier = [], 0
    for rid, req in latest.items():
        ts = req.get("startDate")
        ts = ts if isinstance(ts, (int, float)) else seen_at[rid]
        if lo <= ts <= hi:
            inside.append({**req, "_session": session.get(rid)})
        elif ts < lo:
            earlier += 1
    return sorted(inside, key=lambda r: r.get("startDate") or 0), earlier


def id_gaps(reqs: list[dict]) -> tuple[int | None, int]:
    """Ids Surge skipped within each recorder session: requests the poll may have missed.

    Returns (skipped, unsegmented). Ids restart with each tunnel session, so they are only
    compared inside one recorder session; requests without one (fetched live, or recorded by an
    older recorder) are left out and counted. skipped is None when nothing can be compared."""
    by_session: dict = defaultdict(set)
    unsegmented = 0
    for r in reqs:
        if r.get("_session") and isinstance(r.get("id"), int):
            by_session[r["_session"]].add(r["id"])
        else:
            unsegmented += 1
    if not by_session:
        return None, unsegmented
    skipped = 0
    for ids in by_session.values():
        ids = sorted(ids)
        skipped += sum(b - a - 1 for a, b in zip(ids, ids[1:]))
    return skipped, unsegmented


# ---------------------------------------------------------------- report

def table(header: list[str], rows: list[list], limit: int = 60) -> str:
    def cell(v) -> str:
        return mask(v).replace("|", "\\|").replace("\n", " ")[:120]
    lines = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    lines += ["| " + " | ".join(cell(v) for v in r) + " |" for r in rows[:limit]]
    if len(rows) > limit:
        lines.append(f"\n…{len(rows) - limit} more rows in the session files")
    return "\n".join(lines)


def parse_loon_log(content: str, start: datetime, end: datetime, secrets=()) -> list[dict]:
    """Extract [Error] and [Warn] entries inside [start, end] from a Loon tunnel log snippet."""
    tz = start.tzinfo
    entries: list[dict] = []
    for raw in (content or "").splitlines():
        m = LOON_LOG_LINE.match(raw)
        if not m:
            continue
        try:
            ts = datetime.strptime(m["ts"], "%Y/%m/%d %H:%M:%S").replace(
                microsecond=int(m["ms"] or 0) * 1000,
                tzinfo=tz,
            )
        except ValueError:
            continue
        if start <= ts <= end:
            entries.append({
                "ts": ts,
                "time": ts.strftime("%H:%M:%S"),
                "level": "error" if m["level"] == "Error" else "warn",
                "detail": redact_text(m["rest"].strip(), secrets),
            })
    return entries


def _as_dict(value) -> dict:
    return value if isinstance(value, dict) else {}


def _fmt_ts(ts, tz) -> tuple[float, str, bool]:
    """Safely convert a Unix seconds/milliseconds timestamp into (sort_key, HH:MM:SS, valid)."""
    if isinstance(ts, (int, float)) and not isinstance(ts, bool):
        try:
            if isinstance(ts, int):
                secs = ts / 1000.0 if abs(ts) > 10**11 else float(ts)
            else:
                secs = ts / 1000.0 if abs(ts) > 1e11 else ts
            dt = datetime.fromtimestamp(secs, tz=tz)
            return dt.timestamp(), dt.strftime("%H:%M:%S"), True
        except (OverflowError, OSError, ValueError, TypeError):
            return 0.0, "", False
    return 0.0, str(ts or ""), True


def _validate_loon_nested(tool: str, data: dict, tz) -> list[str]:
    """Detect malformed nested fields in Loon tool payloads so collect records INCOMPLETE."""
    issues: list[str] = []
    if tool == "loon_status":
        for field in ("connections", "traffic"):
            if field in data and data[field] is not None and not isinstance(data[field], dict):
                issues.append(f"{field} is {type(data[field]).__name__} (expected object)")
    elif tool == "loon_dns_status":
        if "ssidServers" in data and data["ssidServers"] is not None:
            servers = data["ssidServers"]
            if not isinstance(servers, list) or any(not isinstance(s, str) for s in servers):
                issues.append("ssidServers must be a list of strings")
    elif tool == "loon_request_list":
        for req in _loon_list_items(data):
            ts = req.get("startTime") or req.get("startedAt") or req.get("time")
            if ts is not None:
                _, _, ok = _fmt_ts(ts, tz)
                if not ok:
                    issues.append("invalid or out-of-range request timestamp")
                    break
    return issues


def _fmt_mib(num) -> str:
    return f"{num / (1024 * 1024):.1f} MiB" if isinstance(num, (int, float)) and not isinstance(num, bool) else "?"


def _loon_top_items(data) -> list[dict]:
    """Normalize loon_request_top items across possible key names (items/groups/top)."""
    if not isinstance(data, dict):
        return []
    for key in ("items", "groups", "top", "results"):
        val = data.get(key)
        if isinstance(val, list):
            return [x for x in val if isinstance(x, dict)]
    return []


def _loon_list_items(data) -> list[dict]:
    if not isinstance(data, dict):
        return []
    for key in ("items", "requests", "results"):
        val = data.get(key)
        if isinstance(val, list):
            return [x for x in val if isinstance(x, dict)]
    return []


def _loon_host_of(item: dict) -> str:
    for key in ("key", "name", "domain", "host", "remoteHost", "url"):
        val = item.get(key)
        if isinstance(val, str) and val:
            return val
    return "?"


def build_report(ctx: dict) -> str:
    start, end, ips = ctx["start"], ctx["end"], ctx["devices"]
    secrets = ctx.get("secrets") or ()
    out = [f"# netdiag {start:%Y-%m-%d %H:%M:%S} → {end:%H:%M:%S} ({start:%z})", ""]
    out.append("## Sources")
    for line in ctx["sources"]:
        out.append(f"- {line}")

    router = [(r, parse_router(r["payload"])) for r in ctx["router"]]
    surge = ctx["surge"]
    loon = _as_dict(ctx.get("loon"))
    active = ctx.get("router_connections")

    out += ["", "## Problems"]
    problems: list[tuple[tuple[int, float, str], list]] = []
    for req in surge:
        issues = surge_problems(req)
        if issues:
            t_str = surge_time(req)
            ts_val = req.get("startDate")
            sort_key = (0, float(ts_val), t_str) if isinstance(ts_val, (int, float)) else (1, 0.0, t_str)
            problems.append((sort_key, [t_str, "surge", surge_host(req), req.get("policyName", ""),
                                        "; ".join(issues)]))
    for row, parsed in router:
        if row.get("level") not in ("info", None) or (parsed and "REJECT" in (parsed["policy"] or "")):
            try:
                r_ts = datetime.fromisoformat(row["t"]).timestamp()
                sort_key = (0, r_ts, row["t"][11:19])
            except (ValueError, KeyError, TypeError):
                sort_key = (1, 0.0, str(row.get("t", ""))[11:19])
            problems.append((sort_key, [row["t"][11:19], f"router/{row.get('level')}",
                                        parsed["host"] if parsed else "", parsed["policy"] if parsed else "",
                                        mask(row["payload"])[:240]]))
    # Aggregate repeated Loon tunnel [Error]/[Warn] lines using full datetime so midnight wraps stay ordered.
    loon_log_agg: dict[tuple[str, str], dict] = {}
    for entry in loon.get("log_issues") or []:
        if not isinstance(entry, dict) or not isinstance(entry.get("detail"), str):
            continue
        level = str(entry.get("level") or "warn")
        key = (level, entry["detail"][:160])
        entry_ts = entry.get("ts")
        entry_time = str(entry.get("time") or "")
        slot = loon_log_agg.get(key)
        if slot is None:
            loon_log_agg[key] = {"ts": entry_ts, "time": entry_time, "count": 1, "detail": entry["detail"]}
        else:
            if isinstance(entry_ts, datetime) and (not isinstance(slot["ts"], datetime) or entry_ts > slot["ts"]):
                slot["ts"] = entry_ts
                slot["time"] = entry_time
            elif not isinstance(slot["ts"], datetime) and entry_time > slot["time"]:
                slot["time"] = entry_time
            slot["count"] += 1
    for (level, _), slot in loon_log_agg.items():
        prefix = f"{slot['count']}x " if slot["count"] > 1 else ""
        sort_key = (0, slot["ts"].timestamp(), slot["time"]) if isinstance(slot["ts"], datetime) else (1, 0.0, slot["time"])
        problems.append((sort_key, [slot["time"], f"loon/{level}", "", "", (prefix + slot["detail"])[:240]]))
    for req in _loon_list_items(loon.get("failed_requests")):
        ts_key, t_str, _ok = _fmt_ts(req.get("startTime") or req.get("startedAt") or req.get("time"), start.tzinfo)
        host = _loon_host_of(req)
        policy = str(req.get("policyPath") or req.get("policy") or req.get("node") or "")
        detail = "; ".join(
            x for x in (
                f"status={req.get('status')}" if req.get("status") else "",
                str(req.get("error") or ""),
                f"rule={req.get('rule')}" if req.get("rule") else "",
            ) if x
        ) or "failed"
        sort_key = (0, ts_key, t_str) if ts_key else (1, 0.0, t_str)
        problems.append((sort_key, [t_str, "loon/request", host, policy, detail[:240]]))
    problems.sort(key=lambda p: p[0])
    out.append(table(["time", "source", "host", "policy", "detail"], [row for _, row in problems]) if problems else "none found")

    st = _as_dict(loon.get("status"))
    if st:
        mem = _as_dict(loon.get("memory"))
        dns = _as_dict(loon.get("dns"))
        rules = _as_dict(loon.get("rules"))
        req_st = _as_dict(loon.get("request_status"))
        conns = _as_dict(st.get("connections"))
        traffic = _as_dict(st.get("traffic"))
        raw_ssid_servers = dns.get("ssidServers")
        if isinstance(raw_ssid_servers, list):
            ssid_servers = ",".join(str(s) for s in raw_ssid_servers if isinstance(s, (str, int, float))) or "none"
        else:
            ssid_servers = "none"
        out += ["", "## Loon summary"]
        summary_rows = [
            ["profile / mode", f"{st.get('activeProfile', '?')} · flow={st.get('flowMode', '?')} · proxy={st.get('proxyMode', '?')}"],
            ["uptime / memory", f"{st.get('uptimeSeconds', '?')} s · used {_fmt_mib(mem.get('usedBytes'))} / peak {_fmt_mib(mem.get('peakBytes'))} / avail {_fmt_mib(mem.get('availableBytes'))}"],
            ["connections (session)", f"total {conns.get('total', '?')} (direct {conns.get('direct', '?')}, proxy {conns.get('proxy', '?')}, reject {conns.get('reject', '?')})"],
            ["traffic (session)", f"direct {_fmt_mib(traffic.get('directBytes'))}, proxy {_fmt_mib(traffic.get('proxyBytes'))}"],
            ["rules / retention", f"{rules.get('count', '?')} enabled rules · retention={'on' if req_st.get('retentionEnabled') else 'off'}"],
            ["DNS", f"ipMode={dns.get('ipMode', '?')}, ssidServers={ssid_servers}, fallback={dns.get('fallback', '?')}"],
        ]
        out.append(table(["metric", "value"], summary_rows))

    loon_top_domains = _loon_top_items(loon.get("top_domain"))
    if loon_top_domains:
        out += ["", f"## Loon top domains in window ({len(loon_top_domains)})"]
        rows = []
        for item in loon_top_domains:
            rows.append([
                _loon_host_of(item),
                item.get("count", item.get("total", "?")),
                item.get("failed", 0),
                item.get("rejected", 0),
                _fmt_mib(item.get("downloadBytes")) if "downloadBytes" in item else "",
            ])
        out.append(table(["domain", "n", "failed", "rejected", "download"], rows))

    loon_rejected = _loon_top_items(loon.get("rejected_top"))
    if loon_rejected:
        out += ["", f"## Loon rejected in window ({len(loon_rejected)}; intended blocks unless a wanted host is here)"]
        rows = [[_loon_host_of(item), item.get("count", item.get("total", "?"))] for item in loon_rejected]
        out.append(table(["domain", "n"], rows))

    if surge:
        out += ["", f"## Surge requests ({len(surge)})"]
        groups: dict = defaultdict(lambda: {"n": 0, "rules": set(), "policies": set(), "remote": set(), "bad": 0})
        for req in surge:
            g = groups[surge_host(req)]
            g["n"] += 1
            g["rules"].add(str(req.get("rule", "")))
            g["policies"].add(" ← ".join(x for x in (req.get("policyName"), req.get("originalPolicyName")) if x))
            g["remote"].add(str(req.get("remoteAddress", "")))
            g["bad"] += bool(surge_problems(req))
        rows = [[h, g["n"], g["bad"], ", ".join(sorted(g["rules"])), ", ".join(sorted(g["policies"])),
                 ", ".join(sorted(g["remote"]))[:60]] for h, g in groups.items()]
        rows.sort(key=lambda r: (-r[2], -r[1]))
        out.append(table(["host", "n", "problems", "rule", "policy ← group", "remote"], rows))

    rejected = [r for r in surge if r.get("rejected")]
    if rejected:
        out += ["", f"## Surge rejected ({len(rejected)}; intended blocks unless a wanted host is here)"]
        groups = defaultdict(lambda: {"n": 0, "rules": set()})
        for req in rejected:
            g = groups[surge_host(req)]
            g["n"] += 1
            g["rules"].add(str(req.get("rule", ""))[:100])
        rows = sorted(([h, g["n"], ", ".join(sorted(g["rules"]))] for h, g in groups.items()), key=lambda r: -r[1])
        out.append(table(["host", "n", "rule"], rows))

    parsed_rows = [p for _, p in router if p]
    if parsed_rows:
        out += ["", f"## Router connections from {', '.join(ips)} ({len(parsed_rows)})"]
        groups = defaultdict(lambda: {"n": 0, "rules": set(), "policies": set(), "ports": set()})
        for p in parsed_rows:
            g = groups[p["host"]]
            g["n"] += 1
            g["rules"].add(p["rule"] or "")
            g["policies"].add(p["policy"] or "")
            g["ports"].add(f"{p['net']}/{p['port']}")
        rows = [[h, g["n"], ", ".join(sorted(g["ports"])), ", ".join(sorted(g["rules"])),
                 ", ".join(sorted(g["policies"]))] for h, g in groups.items()]
        rows.sort(key=lambda r: -r[1])
        out.append(table(["host", "n", "net/port", "rule", "policy [chain]"], rows))

    if surge and parsed_rows:
        both = sorted({surge_host(r).rsplit(":", 1)[0] for r in surge} & {p["host"] for p in parsed_rows})
        out += ["", f"## Hosts seen by both Surge and the router ({len(both)})",
                "Surge sent these to the router (DIRECT at home); the router's rule decided the exit."]
        out.append(", ".join(both[:80]) or "none")

    if loon_top_domains and parsed_rows:
        loon_hosts = {_loon_host_of(item).rsplit(":", 1)[0] for item in loon_top_domains}
        both_loon = sorted(loon_hosts & {p["host"] for p in parsed_rows})
        out += ["", f"## Hosts seen by both Loon and the router ({len(both_loon)})",
                "Hosts observed in both Loon top domains and router logs within the window "
                "(co-occurrence only; inspect loon-request-routing.json to confirm DIRECT handoff)."]
        out.append(", ".join(both_loon[:80]) or "none")

    if active is not None:
        out += ["", f"## Router active connections now ({len(active)})",
                "Snapshot at collection time; these connections may have started before the window."]
        rows = []
        for conn in active:
            meta = conn.get("metadata", {})
            rows.append([meta.get("host") or meta.get("destinationIP", ""),
                         f"{meta.get('network', '')}/{meta.get('destinationPort', '')}",
                         conn.get("rule", ""), " ← ".join(conn.get("chains") or [])])
        out.append(table(["host/IP", "net/port", "rule", "policy chain"], rows)
                   if rows else "No active router connections from the device at collection time.")

    if not surge and not router and not loon_top_domains:
        out += ["", "No new request or router log records collected in this window. "
                "This does not establish that the device had no traffic; check source coverage and the recorder."]
    out += ["", f"Session files: {ctx['session']}"]
    return redact_text("\n".join(out), secrets) + "\n"


# ---------------------------------------------------------------- commands

def service_state() -> str:
    try:
        res = subprocess.run(["systemctl", "--user", "is-active", SERVICE], capture_output=True, text=True)
        return res.stdout.strip() or "unknown"
    except FileNotFoundError:
        return "no systemd"


def last_status(source: str) -> dict | None:
    end = now()
    rows = [r for r in read_records("recorder", end - timedelta(days=2), end) if r.get("source") == source]
    return rows[-1] if rows else None


def probe(cfg, source: str) -> str:
    if source == "loon":
        if not cfg.get("LOON_MCP_URL"):
            return "not configured"
        secrets = config_secrets(cfg)
        try:
            st = loon_call(cfg, "loon_status", {}, timeout=4)
            if not isinstance(st, dict):
                return f"unexpected response ({type(st).__name__})"
            return "reachable"
        except ValueError as exc:
            return f"config error: {redact_text(exc, secrets)}"
        except urllib.error.HTTPError as exc:
            return f"HTTP {exc.code} (check LOON_MCP_TOKEN)"
        except Exception as exc:  # noqa: BLE001
            return f"unreachable ({type(exc).__name__})"
    key = "ROUTER_API" if source == "router" else "SURGE_API"
    if not cfg.get(key):
        return "not configured"
    try:
        api_get(cfg, source, "/version" if source == "router" else "/v1/outbound", timeout=4)
        return "reachable"
    except urllib.error.HTTPError as exc:
        return f"HTTP {exc.code} (check the key)"
    except Exception as exc:  # noqa: BLE001
        return f"unreachable ({type(exc).__name__})"


def probe_loon_summary(cfg: dict[str, str]) -> str:
    """Rich one-line status for Loon MCP used by cmd_status."""
    if not cfg.get("LOON_MCP_URL"):
        return "not configured"
    secrets = config_secrets(cfg)
    try:
        client = LoonMCPClient(cfg)
        st = client.call("loon_status", {}, timeout=4)
    except ValueError as exc:
        return f"config error: {redact_text(exc, secrets)}"
    except urllib.error.HTTPError as exc:
        return f"HTTP {exc.code} (check LOON_MCP_TOKEN)"
    except Exception as exc:  # noqa: BLE001
        return f"unreachable ({type(exc).__name__})"
    if not isinstance(st, dict):
        return f"unexpected response ({type(st).__name__})"
    safe_st = redact_json(st, secrets)
    parts = [f"mode={safe_st.get('flowMode', '?')}", str(safe_st.get("proxyMode") or "?")]
    try:
        req_st = client.call("loon_request_status", {}, timeout=4)
        if isinstance(req_st, dict):
            parts.append(f"retention={'on' if req_st.get('retentionEnabled') else 'off'}")
    except Exception:  # noqa: BLE001
        pass
    try:
        mem = client.call("loon_memory", {}, timeout=4)
        if isinstance(mem, dict) and "usedBytes" in mem:
            parts.append(f"mem={_fmt_mib(mem['usedBytes'])}")
    except Exception:  # noqa: BLE001
        pass
    return redact_text(f"live reachable ({', '.join(parts)}; on-demand, no background poller)", secrets)


def collect_loon(cfg: dict[str, str], start: datetime, end: datetime, save, sources: list[str], gaps: list[str]) -> dict:
    """Collect on-demand read-only diagnostics from Loon MCP if configured and reachable."""
    if not cfg.get("LOON_MCP_URL"):
        sources.append("Loon MCP: not configured")
        return {}
    secrets = config_secrets(cfg)
    try:
        client = LoonMCPClient(cfg)
        st = client.call("loon_status", {}, timeout=5)
    except ValueError as exc:
        msg = redact_text(exc, secrets)
        gaps.append(f"Loon MCP config error: {msg}")
        sources.append(f"Loon MCP: config error ({msg})")
        return {}
    except urllib.error.HTTPError as exc:
        sources.append(f"Loon MCP: HTTP {exc.code} (check LOON_MCP_TOKEN)")
        return {}
    except Exception as exc:  # noqa: BLE001
        sources.append(f"Loon MCP: unreachable ({type(exc).__name__})")
        return {}

    if not isinstance(st, dict):
        save("loon-status.json", redact_json({"error": f"unexpected type {type(st).__name__}", "data": st}, secrets))
        gaps.append(f"Loon loon_status returned unexpected type {type(st).__name__}")
        sources.append(f"Loon MCP: malformed loon_status ({type(st).__name__})")
        return {}

    safe_st = redact_json(st, secrets)
    for issue in _validate_loon_nested("loon_status", safe_st, start.tzinfo):
        gaps.append(f"Loon loon_status malformed field: {issue}")
    loon: dict = {"status": safe_st}

    def fetch(tool: str, arguments: dict, file_name: str, key: str | None = None):
        try:
            data = client.call(tool, arguments, timeout=8)
        except Exception as exc:  # noqa: BLE001
            err_text = redact_text(exc, secrets)
            save(file_name, {"error": err_text})
            gaps.append(f"Loon {tool} failed: {type(exc).__name__}: {err_text[:120]}")
            return None
        safe_data = redact_json(data, secrets)
        if not isinstance(safe_data, dict):
            save(file_name, {"error": f"unexpected type {type(safe_data).__name__}", "data": safe_data})
            gaps.append(f"Loon {tool} returned unexpected type {type(safe_data).__name__}")
            return None
        for issue in _validate_loon_nested(tool, safe_data, start.tzinfo):
            gaps.append(f"Loon {tool} malformed field: {issue}")
        save(file_name, safe_data)
        if key is not None:
            loon[key] = safe_data
        return safe_data

    mem = fetch("loon_memory", {}, "loon-memory.json", "memory")
    save("loon-status.json", {"status": safe_st, "memory": mem})
    fetch("loon_dns_status", {}, "loon-dns.json", "dns")
    fetch("loon_rule_stats", {}, "loon-rules.json", "rules")
    req_st = fetch("loon_request_status", {}, "loon-request-status.json", "request_status")
    log_tail = fetch("loon_log_get", {"tail": True}, "loon-log-tail.json")
    if isinstance(log_tail, dict) and isinstance(log_tail.get("content"), str):
        loon["log_issues"] = parse_loon_log(log_tail["content"], start, end, secrets=secrets)
        if isinstance(log_tail.get("offset"), int) and log_tail["offset"] > 0:
            sources.append("Loon tunnel log: tail 16 KiB only (older entries in window may be omitted)")

    retention_on = bool(isinstance(req_st, dict) and req_st.get("accessAllowed") and req_st.get("retentionEnabled"))
    if retention_on:
        window = {
            "since": start.isoformat(timespec="seconds"),
            "until": end.isoformat(timespec="seconds"),
        }
        fetch("loon_request_stats", window, "loon-request-stats.json", "request_stats")
        fetch("loon_request_top", {**window, "groupBy": "domain", "limit": 30},
              "loon-request-top-domain.json", "top_domain")
        fetch("loon_request_top", {**window, "groupBy": "policy", "limit": 20},
              "loon-request-top-policy.json", "top_policy")
        fetch("loon_request_routing", window, "loon-request-routing.json", "routing")
        fetch("loon_request_list", {**window, "status": ["failed", "mitm_failed"], "limit": 50},
              "loon-requests-failed.json", "failed_requests")
        fetch("loon_request_top", {**window, "groupBy": "domain", "status": ["rejected"], "limit": 30},
              "loon-requests-rejected.json", "rejected_top")
        sources.append(
            f"Loon MCP: reachable (mode={safe_st.get('flowMode', '?')}, {safe_st.get('proxyMode', '?')}, retention=on)"
        )
    else:
        reason = "retention=off; enable Retain Request Records in Loon for per-request stats"
        if isinstance(req_st, dict) and not req_st.get("accessAllowed", True):
            reason = "network diagnostics access disabled on Loon"
        sources.append(
            f"Loon MCP: reachable (mode={safe_st.get('flowMode', '?')}, {safe_st.get('proxyMode', '?')}, {reason})"
        )
    return loon


def v6_status_line(cfg: dict) -> str:
    conf, error = v6_config(cfg)
    if error:
        return f"config error: {error}"
    if not conf:
        return "not configured (IPv4/explicit DEVICE_IPS only)"
    at = now()
    state, reasons = v6_snapshot(conf, at)
    if state is None:
        return f"INCOMPLETE: {'; '.join(reasons)}"
    labels = [attribute(state, a, at)[0] for a in state["addrs"]]
    holds = sum(e["state"] == "hold" for e in state["addrs"].values())
    line = (f"snapshot v{state['version']}, last success {state.get('last_success_at') or 'never'}, "
            f"addresses current {labels.count('current')} grace {labels.count('grace')} hold {holds}")
    return line + (f"; INCOMPLETE: {'; '.join(reasons)}" if reasons else "")


def cmd_status(_args) -> int:
    cfg = load_config()
    print(f"config: {CONFIG} ({'present' if CONFIG.exists() else 'missing'})")
    print(f"recorder service: {service_state()}")
    for source in ("router", "surge"):
        st = last_status(source)
        rec = f"{st['state']}{' via ' + st['route'] if st.get('route') else ''} since {st['t']}" if st else "no status yet"
        print(f"{source}: live {probe(cfg, source)}; recorder {rec}")
    print(f"loon: {probe_loon_summary(cfg)}")
    if cfg.get("SURGE_API_USB"):
        host, port = USBMUX.split(":")
        try:
            import socket
            socket.create_connection((host, int(port)), timeout=2).close()
            usbmux = "up"
        except OSError:
            usbmux = "down (open the Windows Apple Devices app once after a reboot)"
        print(f"USB route: usbmuxd {usbmux}; forward service {subprocess.run(['systemctl', '--user', 'is-active', USB_SERVICE], capture_output=True, text=True).stdout.strip()}")
    print(f"ipv6 attribution: {v6_status_line(cfg)}")
    for ip in device_ips(cfg):
        res = subprocess.run(["ping", "-c", "1", "-W", "2", ip], capture_output=True)
        print(f"device {ip}: {'answers ping' if res.returncode == 0 else 'no ping reply (asleep or away)'}")
    return 0


def cmd_collect(args) -> int:
    cfg = load_config()
    end = now()
    start = end - args.since
    session = STATE / "sessions" / f"{end:%Y-%m-%dT%H%M%S}"
    session.mkdir(parents=True, exist_ok=True)
    os.chmod(STATE, 0o700)

    def save(name: str, data) -> None:
        (session / name).write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")

    sources = [f"recorder service: {service_state()}"]
    gaps = []  # live data that could not be fetched; the report says so instead of failing
    router_rows = read_records("router", start, end)
    save("router-log.json", router_rows)
    v6_rows = [r for r in router_rows if r.get("v6")]
    sources.append(f"router log lines from the device: {len(router_rows)}"
                   + (f" (IPv6 {len(v6_rows)}, of which grace {sum(r['v6'] == 'grace' for r in v6_rows)})"
                      if v6_rows else ""))
    sources += v6_sources(cfg, start, end)
    conf, _error = v6_config(cfg)
    v6_state = None
    if conf:
        v6_state, reasons = v6_snapshot(conf, end)
        gaps += [f"IPv6 current snapshot: {r}" for r in reasons]

    def from_device(conn: dict) -> bool:
        sip = conn.get("metadata", {}).get("sourceIP")
        return sip in device_ips(cfg) or bool(v6_state and sip and ":" in sip and attribute(v6_state, sip, end)[0])

    mine = None  # None means unavailable; an empty list is a successful empty snapshot.
    state = probe(cfg, "router")
    if state == "reachable":
        try:
            conns = api_get(cfg, "router", "/connections").get("connections") or []
            mine = [c for c in conns if from_device(c)]
            save("router-connections.json", mine)
            sources.append(f"router /connections now: {len(mine)} open from the device")
        except Exception as exc:  # noqa: BLE001
            gaps.append(f"router /connections failed: {type(exc).__name__}: {str(exc)[:120]}")
    else:
        sources.append(f"router API: {state}")

    loon = collect_loon(cfg, start, end, save, sources, gaps)

    surge_rows = read_records("surge", start, end)
    live = []
    state = probe(cfg, "surge")
    if state == "reachable":
        try:
            live = api_get(cfg, "surge", "/v1/requests/recent").get("requests", [])
        except Exception as exc:  # noqa: BLE001
            gaps.append(f"Surge /v1/requests/recent failed: {type(exc).__name__}: {str(exc)[:120]}")
        for name, path in (("surge-dns.json", "/v1/dns"), ("surge-events.json", "/v1/events"),
                           ("surge-modules.json", "/v1/modules"), ("surge-outbound.json", "/v1/outbound"),
                           ("surge-policy-groups.json", "/v1/policy_groups")):
            try:
                save(name, api_get(cfg, "surge", path))
            except Exception as exc:  # noqa: BLE001
                save(name, {"error": str(exc)})
                gaps.append(f"Surge {path} failed: {type(exc).__name__}")
        sources.append(f"Surge API: reachable via {surge_route(cfg)}, so Surge is the active VPN")
    elif loon.get("status"):
        sources.append(f"Surge API: {state}")
    else:
        sources.append(f"Surge API: {state}; if the repro used QX or Loon, only the router view exists")
    surge, earlier = merge_surge(surge_rows, live, start, end)
    save("surge-requests.json", surge)
    if surge or state == "reachable":
        sources.append(f"Surge requests started in window: {len(surge)}"
                       + (f"; {earlier} earlier requests were still updated in it (not listed)" if earlier else ""))
        missed, unsegmented = id_gaps(surge)
        if missed is None:
            sources.append("Surge missed-request estimate: not possible (no recorder session data in window)")
        elif missed or unsegmented:
            sources.append(f"Surge request ids skipped in window: {missed} (possibly missed by the poll; counts are a lower bound)"
                           + (f"; {unsegmented} requests without session data not compared" if unsegmented else ""))
    sources += [f"INCOMPLETE: {g}" for g in gaps]
    for st in (last_status("router"), last_status("surge")):
        if st:
            sources.append(f"recorder {st['source']}: {st['state']} since {st['t']}"
                           + (f" ({st['error']})" if st.get("error") else ""))

    ctx = {"start": start, "end": end, "devices": device_ips(cfg), "sources": sources,
           "router": router_rows, "router_connections": mine, "surge": surge, "loon": loon,
           "secrets": config_secrets(cfg), "session": session}
    report = build_report(ctx)
    (session / "report.md").write_text(report, encoding="utf-8")
    print(report)
    return 0


def cmd_get(args) -> int:
    cfg = load_config()
    secrets = config_secrets(cfg)
    raw_tool_args = getattr(args, "tool_args", None)
    has_tool_args = isinstance(raw_tool_args, str)
    if args.source == "loon":
        tool_args: dict = {}
        if has_tool_args:
            try:
                parsed = json.loads(raw_tool_args)
            except ValueError as exc:
                print(f"invalid --tool-args JSON: {redact_text(exc, secrets)}", file=sys.stderr)
                return 2
            if not isinstance(parsed, dict):
                print("--tool-args must be a JSON object", file=sys.stderr)
                return 2
            tool_args = parsed
        try:
            data = loon_call(cfg, args.path, tool_args)
        except ValueError as exc:
            print(redact_text(exc, secrets), file=sys.stderr)
            return 2
        except (LoonMCPError, urllib.error.HTTPError, urllib.error.URLError, OSError, RuntimeError) as exc:
            print(f"Loon MCP error: {redact_text(exc, secrets)}", file=sys.stderr)
            return 1
        print(json.dumps(redact_json(data, secrets), ensure_ascii=False, indent=1))
        return 0
    if has_tool_args:
        print("--tool-args is only supported for source=loon", file=sys.stderr)
        return 2
    if not args.path.startswith("/"):
        print("path must start with /", file=sys.stderr)
        return 2
    print(json.dumps(redact_json(api_get(cfg, args.source, args.path), secrets), ensure_ascii=False, indent=1))
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("record").set_defaults(func=cmd_record)
    sub.add_parser("install-service").set_defaults(func=cmd_install_service)
    sub.add_parser("status").set_defaults(func=cmd_status)
    p = sub.add_parser("collect")
    p.add_argument("--since", type=parse_since, default=timedelta(minutes=15))
    p.set_defaults(func=cmd_collect)
    p = sub.add_parser("get")
    p.add_argument("source", choices=["surge", "router", "loon"])
    p.add_argument("path", help="API path (/...) for surge/router, or read-only MCP tool name (loon_*) for loon")
    p.add_argument("--tool-args", dest="tool_args", default=None,
                   help="JSON object arguments for source=loon (read-only tools only)")
    p.set_defaults(func=cmd_get)
    args = ap.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
