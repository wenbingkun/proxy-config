#!/usr/bin/env python3
"""Offline checks for scripts/netdiag.py: router log parsing, Surge problem detection and the report."""
from __future__ import annotations

import io
import re
import sys
import tempfile
import urllib.error
from contextlib import redirect_stdout
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import netdiag  # noqa: E402

DEVICE = "192.0.2.60"


def main() -> int:
    ok = netdiag.parse_router(f"[TCP] {DEVICE}:60641 --> gspe79-cn-ssl.ls.apple.com:443 "
                              "match RuleSet(Apple) using 🍎 苹果服务[DIRECT]")
    assert ok and ok["host"] == "gspe79-cn-ssl.ls.apple.com" and ok["port"] == "443", ok
    assert ok["rule"] == "RuleSet(Apple)" and ok["policy"] == "🍎 苹果服务[DIRECT]", ok
    final = netdiag.parse_router(f"[UDP] {DEVICE}:5353 --> 1.2.3.4:443 doesn't match any rule using DIRECT")
    assert final and final["policy"] == "DIRECT" and final["rule"] is None, final
    dial_error = (f"[TCP] dial 🤖 人工智能 (match RuleSet/Gemini) {DEVICE}:51234 --> "
                  "gemini.google.com:443 error: i/o timeout")
    assert netdiag.parse_router(dial_error) is None

    t0 = datetime(2026, 10, 4, 15, 0, tzinfo=datetime.now().astimezone().tzinfo)
    good = {"id": 1, "startDate": t0.timestamp() + 10, "remoteHost": "www.apple.com:443",
            "policyName": "DIRECT", "rule": "SUBNET", "status": "Completed", "completed": True,
            "notes": ["[Rule] Policy decision path: DIRECT"]}
    bad = {"id": 2, "startDate": t0.timestamp() + 20, "remoteHost": "api.example.com:443",
           "policyName": "🚀 节点选择", "rule": "FINAL", "status": "Completed", "failed": True,
           "notes": ["[Connect] Connection to proxy failed: timed out"],
           "timingRecords": [{"name": "Rule Evaluating", "durationInMillisecond": 4200}]}
    assert netdiag.surge_problems(good) == []
    issues = netdiag.surge_problems(bad)
    assert "failed" in issues and any("timed out" in i for i in issues) and any("slow" in i for i in issues), issues

    old = dict(good, id=3, startDate=t0.timestamp() - 3600)
    merged, earlier = netdiag.merge_surge([{"t": t0.isoformat(), "request": dict(bad, failed=False)}],
                                          [good, bad, old], t0, t0 + timedelta(minutes=5))
    assert [r["id"] for r in merged] == [1, 2] and merged[1]["failed"] is True and earlier == 1, merged

    ctx = {"start": t0, "end": t0 + timedelta(minutes=5), "devices": [DEVICE], "sources": ["test"],
           "router": [{"t": t0.isoformat(), "level": "info",
                       "payload": f"[TCP] {DEVICE}:1 --> www.apple.com:443 match RuleSet(Apple) using DIRECT"},
                      {"t": t0.isoformat(), "level": "warning", "payload": dial_error}],
           "surge": merged, "session": "/tmp/x"}
    report = netdiag.build_report(ctx)
    for needle in ("## Problems", "api.example.com:443", "gemini.google.com", "## Surge requests (2)",
                   "## Router connections", "www.apple.com"):
        assert needle in report, (needle, report)

    blocked = {"id": 4, "startDate": t0.timestamp() + 30, "remoteHost": "ad.example.com:443", "policyName": "REJECT",
               "rejected": True, "failed": True, "rule": "SUBNET SSID:MyHome", "notes": ["pre-matching reject"]}
    assert netdiag.surge_problems(blocked) == []
    report = netdiag.build_report(dict(ctx, surge=merged + [blocked]))
    assert "## Surge rejected (1" in report and "MyHome" not in report and "SSID:<home>" in report, report

    check_window(t0, good)
    check_ssid()
    check_router_source()
    check_config_example()
    check_collect_degrades(t0, good)
    check_active_connections()
    check_loon_mcp(t0)
    assert netdiag.parse_since("15m") == timedelta(minutes=15)
    print("netdiag tests passed")
    return 0


def check_window(t0, good) -> None:
    """A request belongs to the window by its startDate, never by when the recorder sampled it."""
    end = t0 + timedelta(minutes=15)
    sampled_now = (t0 + timedelta(minutes=10)).isoformat()
    restart_old = dict(good, id=7, startDate=t0.timestamp() - 3600)    # recorder restart re-reads it
    finished_old = dict(good, id=8, startDate=t0.timestamp() - 60, completed=True)
    at_start = dict(good, id=9, startDate=t0.timestamp())
    at_end = dict(good, id=10, startDate=end.timestamp())
    after = dict(good, id=11, startDate=end.timestamp() + 1)
    reused = dict(good, id=9, startDate=t0.timestamp() + 30)            # same id after a VPN restart
    rows = [{"t": sampled_now, "session": "s1", "request": r} for r in (restart_old, finished_old, at_start, at_end, reused)]
    merged, earlier = netdiag.merge_surge(rows, [after], t0, end)
    assert [(r["id"], r["startDate"]) for r in merged] == [
        (9, t0.timestamp()), (9, t0.timestamp() + 30), (10, end.timestamp())], merged
    assert earlier == 2, earlier
    s = lambda sid, *ids: [{"id": i, "_session": sid} for i in ids]  # noqa: E731
    assert netdiag.id_gaps(s("a", 1, 4, 5)) == (2, 0)
    assert netdiag.id_gaps(s("a", 98, 99) + s("b", 1, 2)) == (0, 0)        # restart, both runs complete
    assert netdiag.id_gaps(s("a", 5, 6, 7) + s("b", 1, 2, 6)) == (3, 0)    # overlapping numbers, gap in b only
    assert netdiag.id_gaps([{"id": 98}, {"id": 99}, {"id": 1}, {"id": 2}]) == (None, 4)  # cannot tell runs apart
    assert netdiag.id_gaps(s("a", 1, 2) + [{"id": 9}]) == (0, 1)            # a live-only request is left out
    assert netdiag.burst_check(0, [1, 2, 3]) == (3, False, False)           # first poll
    assert netdiag.burst_check(10, list(range(5, 16))) == (15, False, False)  # steady
    assert netdiag.burst_check(10, list(range(20, 70))) == (69, True, False)  # gap: some were missed
    assert netdiag.burst_check(10, list(range(11, 41))) == (40, True, False)  # 30 new at once
    assert netdiag.burst_check(4653, [1, 2]) == (2, False, True)            # tunnel restart
    assert netdiag.burst_check(99, [1, 2]) == (2, False, True)              # restart with close numbers


def check_ssid() -> None:
    for raw in ("SUBNET,SSID:My Home Network,DIRECT", "SUBNET SSID:My Home Network (在家直连)",
                'SUBNET,SSID:"My Home, 5G",DIRECT', "SUBNET SSID:" + "Long Name " * 20):
        out = netdiag.mask(raw)
        assert "Home" not in out and "Long" not in out and "SSID:<home>" in out, (raw, out)
    assert netdiag.mask("SUBNET SSID:My Home Network (在家直连)").endswith("(在家直连)")
    loon_line = "2026/12/26 04:09:04:768  [Base]  Net Environment:My Home 5G IP:192.0.2.60 Proxy Mode:TUN Only"
    masked_loon = netdiag.mask(loon_line)
    assert "My Home 5G" not in masked_loon and "Net Environment:<home> IP:192.0.2.60" in masked_loon, masked_loon
    cell = netdiag.table(["rule"], [["SUBNET SSID:" + "Long Name " * 20]])
    assert "Long" not in cell and "SSID:<home>" in cell, cell


def check_router_source() -> None:
    assert netdiag.source_ip(f"[TCP] {DEVICE}:1 --> a.com:443 match X using DIRECT") == DEVICE
    assert netdiag.source_ip(f"[TCP] 192.0.2.5:1 --> {DEVICE}:62078 match X using DIRECT") == "192.0.2.5"
    assert netdiag.source_ip(f"[TCP] 192.0.2.160:1 --> a.com:443 match X using DIRECT") != DEVICE
    assert netdiag.source_ip("[UDP] [fe80::1]:5353 --> b.com:443 match X using DIRECT") == "fe80::1"


def check_config_example() -> None:
    """The env example in docs/netdiag.md must parse into usable URLs."""
    doc = (ROOT / "docs" / "netdiag.md").read_text(encoding="utf-8")
    block = re.search(r"```sh\n(.*?ROUTER_API.*?)```", doc, re.S)[1]
    block = re.sub(r"<[^>]+>", "192.0.2.60", block.replace("    ", ""))
    with tempfile.TemporaryDirectory() as tmp:
        env = Path(tmp) / "env"
        env.write_text("\n".join(line.strip() for line in block.splitlines()))
        env.chmod(0o600)
        with mock.patch.object(netdiag, "CONFIG", env):
            cfg = netdiag.load_config()
    for key in ("ROUTER_API", "SURGE_API"):
        assert re.fullmatch(r"http://[0-9.]+:\d+", cfg[key]), (key, cfg[key])
    assert re.fullmatch(r"http://[0-9.]+:\d+/mcp", cfg["LOON_MCP_URL"]), cfg["LOON_MCP_URL"]


def check_collect_degrades(t0, good) -> None:
    """A live fetch that fails after probe() said reachable must not lose the recorded data."""
    with tempfile.TemporaryDirectory() as tmp:
        state = Path(tmp)
        rec = state / "records" / netdiag.now().strftime("%Y-%m-%d")
        rec.mkdir(parents=True)
        recent = dict(good, id=21, startDate=netdiag.now().timestamp() - 30)
        (rec / "surge.jsonl").write_text(
            '{"t": "%s", "request": %s}\n' % (netdiag.now().isoformat(), __import__("json").dumps(recent)))
        cfg = {"ROUTER_API": "http://r", "SURGE_API": "http://s", "DEVICE_IPS": DEVICE}

        def boom(*_a, **_k):
            raise TimeoutError("timed out")

        args = mock.Mock(since=timedelta(minutes=5))
        out = io.StringIO()
        with mock.patch.multiple(netdiag, STATE=state, load_config=lambda: cfg, api_get=boom,
                                 probe=lambda *_a: "reachable", service_state=lambda: "active"), \
                redirect_stdout(out):
            assert netdiag.cmd_collect(args) == 0
    report = out.getvalue()
    assert "INCOMPLETE: router /connections failed: TimeoutError" in report, report
    assert "INCOMPLETE: Surge /v1/requests/recent failed" in report, report
    assert "Surge requests started in window: 1" in report and "www.apple.com" in report, report


def check_active_connections() -> None:
    """A snapshot alone must show the device's connections, even without opening logs."""
    connection = {"metadata": {"sourceIP": DEVICE, "host": "active.example.com",
                               "network": "tcp", "destinationPort": "443"},
                  "rule": "Domain", "chains": ["DIRECT"]}
    other = {"metadata": {"sourceIP": "192.0.2.99", "host": "other.example.com"}}
    for snapshot in ([connection, other], [], TimeoutError("offline")):
        def fetch(*_args, **_kwargs):
            if isinstance(snapshot, Exception):
                raise snapshot
            return {"connections": snapshot}

        with tempfile.TemporaryDirectory() as tmp:
            out = io.StringIO()
            with mock.patch.multiple(
                netdiag, STATE=Path(tmp), load_config=lambda: {"DEVICE_IPS": DEVICE},
                service_state=lambda: "active", api_get=fetch,
                probe=lambda _cfg, source: "reachable" if source == "router" else "not configured",
            ), redirect_stdout(out):
                assert netdiag.cmd_collect(mock.Mock(since=timedelta(minutes=15))) == 0
            report = out.getvalue()
        assert "No traffic from the device" not in report, report
        assert "No new request or router log records collected" in report, report
        assert "other.example.com" not in report, report
        if isinstance(snapshot, Exception):
            assert "INCOMPLETE: router /connections failed" in report, report
            assert "No active router connections" not in report, report
            assert "## Router active connections now" not in report, report
        elif snapshot:
            for text in ("Router active connections now (1)", "active.example.com", "tcp/443", "Domain", "DIRECT"):
                assert text in report, (text, report)
        else:
            assert "Router active connections now (0)" in report, report
            assert "No active router connections" in report, report


def check_loon_mcp(t0) -> None:
    """Loon MCP Streamable HTTP parsing, log window aggregation, and collect/report integration."""
    # SSE and JSON response parsing (including strict JSON-RPC id correlation)
    sse = (
        b"event: message\n"
        b'data: {"jsonrpc":"2.0","id":2,"result":{"content":[{"type":"text","text":"{\\"flowMode\\":\\"rule\\"}"}]}}\n\n'
    )
    msg = netdiag.parse_mcp_response(sse, "text/event-stream", expected_id=2)
    assert netdiag.unwrap_mcp_tool_result(msg) == {"flowMode": "rule"}, msg
    for bad_body, bad_ctype in (
        (b'{"jsonrpc":"2.0","id":9,"result":{"content":[]}}', "application/json"),
        (b'data: {"jsonrpc":"2.0","id":9,"result":{"content":[]}}\n\n', "text/event-stream"),
        (b'{"jsonrpc":"2.0","id":true,"result":{"content":[]}}', "application/json"),
        (b'data: {"jsonrpc":"2.0","id":true,"result":{"content":[]}}\n\n', "text/event-stream"),
    ):
        try:
            netdiag.parse_mcp_response(bad_body, bad_ctype, expected_id=1)
        except netdiag.LoonMCPError:
            pass
        else:
            raise AssertionError(f"mismatched/boolean JSON-RPC id accepted: {bad_ctype} {bad_body!r}")

    # Incremental SSE stream must also reject boolean id=true when expecting integer id=1.
    class BoolIdSSEResp:
        def __init__(self):
            self.headers = {"Content-Type": "text/event-stream"}
            self._lines = iter((
                b'data: {"jsonrpc":"2.0","id":true,"result":{"protocolVersion":"2025-03-26"}}\n',
                b"\n",
            ))

        def readline(self, _limit=-1):
            return next(self._lines, b"")

        def __enter__(self):
            return self

        def __exit__(self, *_a):
            return False

    try:
        netdiag._read_sse_stream(BoolIdSSEResp(), expected_id=1)
    except netdiag.LoonMCPError:
        pass
    else:
        raise AssertionError("incremental SSE accepted boolean id=true for expected_id=1")

    # Persistent SSE stream stops immediately after matching event without waiting for EOF.
    class PersistentSSEResp:
        def __init__(self):
            self.headers = {"Content-Type": "text/event-stream", "Mcp-Session-Id": "sess-sse"}
            self._lines = iter((
                b"event: message\n",
                b'data: {"jsonrpc":"2.0","id":1,"result":{"protocolVersion":"2025-03-26"}}\n',
                b"\n",
            ))

        def readline(self, _limit=-1):
            try:
                return next(self._lines)
            except StopIteration:
                raise AssertionError("client kept reading persistent SSE stream past matching event")

        def __enter__(self):
            return self

        def __exit__(self, *_a):
            return False

    # LoonMCPClient handshake: initialize -> Mcp-Session-Id -> notifications/initialized -> tools/call
    seen_reqs = []

    class FakeResp:
        def __init__(self, body: bytes, headers: dict[str, str]):
            self._body = body
            self.headers = headers

        def read(self, _limit=-1) -> bytes:
            return self._body

        def __enter__(self):
            return self

        def __exit__(self, *_a):
            return False

    def fake_open(req, timeout, allow_redirects=True):
        assert allow_redirects is False
        body = __import__("json").loads(req.data.decode("utf-8"))
        seen_reqs.append((body["method"], req.headers.get("Mcp-session-id"), req.headers.get("Authorization")))
        if body["method"] == "initialize":
            return PersistentSSEResp()
        if body["method"] == "notifications/initialized":
            return FakeResp(b"", {"Content-Type": "application/json"})
        assert body["method"] == "tools/call"
        if body["params"]["name"] == "loon_status":
            return FakeResp(
                b'{"jsonrpc":"2.0","id":2,"result":{"content":[{"type":"text","text":"{\\"flowMode\\":\\"rule\\"}"}]}}',
                {"Content-Type": "application/json"},
            )
        return FakeResp(
            b'{"jsonrpc":"2.0","id":3,"result":{"isError":true,"content":[{"type":"text","text":"retention_disabled"}]}}',
            {"Content-Type": "application/json"},
        )

    client_cfg = {"LOON_MCP_URL": "http://192.0.2.60:9270/mcp", "LOON_MCP_TOKEN": "A1b2C3d4E5f6G7h8I9j0K1l2M3n4"}
    with mock.patch.object(netdiag, "api_open", side_effect=fake_open):
        client = netdiag.LoonMCPClient(client_cfg)
        assert client.call("loon_status") == {"flowMode": "rule"}
        try:
            client.call("loon_request_stats")
        except netdiag.LoonMCPError as exc:
            assert "retention_disabled" in str(exc), exc
        else:
            raise AssertionError("isError did not raise LoonMCPError")
    assert [m for m, _, _ in seen_reqs] == ["initialize", "notifications/initialized", "tools/call", "tools/call"]
    assert seen_reqs[1][1] == "sess-sse" and seen_reqs[2][1] == "sess-sse" and seen_reqs[3][1] == "sess-sse", seen_reqs

    # Empty initialize result, boolean id=true on initialize, and 503 on notifications/initialized must fail.
    for bad_init_resp in (
        FakeResp(b'{"jsonrpc":"2.0","id":1,"result":{}}', {"Content-Type": "application/json"}),
        FakeResp(b'{"jsonrpc":"2.0","id":true,"result":{"protocolVersion":"2025-03-26"}}', {"Content-Type": "application/json"}),
        BoolIdSSEResp(),
    ):
        with mock.patch.object(netdiag, "api_open", return_value=bad_init_resp):
            bad_init = netdiag.LoonMCPClient(client_cfg)
            try:
                bad_init.initialize()
            except netdiag.LoonMCPError:
                assert bad_init._initialized is False
            else:
                raise AssertionError(f"invalid initialize response accepted: {bad_init_resp}")

    def notif_503(req, timeout, allow_redirects=True):
        body = __import__("json").loads(req.data.decode("utf-8"))
        if body["method"] == "initialize":
            return FakeResp(
                b'{"jsonrpc":"2.0","id":1,"result":{"protocolVersion":"2025-03-26"}}',
                {"Content-Type": "application/json"},
            )
        raise urllib.error.HTTPError(req.full_url, 503, "Service Unavailable", {}, None)

    with mock.patch.object(netdiag, "api_open", side_effect=notif_503):
        bad_notif = netdiag.LoonMCPClient(client_cfg)
        try:
            bad_notif.initialize()
        except urllib.error.HTTPError as exc:
            assert exc.code == 503 and bad_notif._initialized is False
        else:
            raise AssertionError("HTTP 503 on notifications/initialized accepted")

    # Cross-midnight log aggregation must keep the later timestamp (00:01 after 23:59).
    mid_start = datetime(2026, 12, 25, 23, 55, tzinfo=t0.tzinfo)
    mid_end = datetime(2026, 12, 26, 0, 5, tzinfo=t0.tzinfo)
    mid_logs = netdiag.parse_loon_log(
        "2026/12/25 23:59:10:000  [Error]  repeated boom\n"
        "2026/12/26 00:01:20:000  [Error]  repeated boom\n",
        mid_start, mid_end,
    )
    mid_report = netdiag.build_report({
        "start": mid_start, "end": mid_end, "devices": [DEVICE], "sources": ["test"],
        "router": [], "surge": [], "loon": {"log_issues": mid_logs}, "session": "/tmp/x",
    })
    assert "| 00:01:20 | loon/error |" in mid_report and "2x repeated boom" in mid_report, mid_report

    # Single-fault isolation tests: each malformed payload individually must succeed,
    # record INCOMPLETE, and preserve router records.
    base_good = {
        "loon_status": {"flowMode": "rule", "proxyMode": "tun_only", "connections": {"total": 1}, "traffic": {"directBytes": 0}},
        "loon_memory": {"usedBytes": 1024, "peakBytes": 2048, "availableBytes": 4096},
        "loon_dns_status": {"ipMode": "dual", "ssidServers": ["system"], "fallback": True},
        "loon_rule_stats": {"count": 10},
        "loon_request_status": {"accessAllowed": True, "retentionEnabled": True},
        "loon_log_get": {"content": "", "offset": 4096},
        "loon_request_stats": {"total": 1},
        "loon_request_top": {"items": []},
        "loon_request_routing": {"items": []},
        "loon_request_list": {"items": []},
    }
    single_faults = (
        ("loon_memory", ["not", "a", "dict"], "INCOMPLETE: Loon loon_memory returned unexpected type list"),
        ("loon_status", ["not-a-dict"], "INCOMPLETE: Loon loon_status returned unexpected type list"),
        ("loon_status", {"flowMode": "rule", "proxyMode": "tun_only", "connections": 42}, "INCOMPLETE: Loon loon_status malformed field: connections"),
        ("loon_dns_status", {"ipMode": "dual", "ssidServers": [{"bad": 1}], "fallback": True}, "INCOMPLETE: Loon loon_dns_status malformed field: ssidServers"),
        ("loon_request_list", {"items": [{"host": "bad-ts.example.com", "startTime": 10**20, "status": "failed"}]}, "INCOMPLETE: Loon loon_request_list malformed field: invalid or out-of-range request timestamp"),
        ("loon_request_list", {"items": [{"host": "huge-ts.example.com", "startTime": 10**320, "status": "failed"}]}, "INCOMPLETE: Loon loon_request_list malformed field: invalid or out-of-range request timestamp"),
    )
    for fault_tool, fault_val, expected_gap in single_faults:
        fault_map = {**base_good, fault_tool: fault_val}

        class SingleFaultClient:
            def __init__(self, _cfg):
                pass

            def call(self, tool, arguments=None, timeout=8):
                return fault_map[tool]

        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            rec = state / "records" / mid_end.strftime("%Y-%m-%d")
            rec.mkdir(parents=True)
            (rec / "router.jsonl").write_text(
                '{"t": "%s", "level": "info", "payload": "[TCP] %s:1234 --> router-kept.example.com:443 match RuleSet(Dev) using DIRECT"}\n'
                % ((mid_end - timedelta(minutes=1)).isoformat(), DEVICE),
                encoding="utf-8",
            )
            out_bad = io.StringIO()
            with mock.patch.multiple(
                netdiag, STATE=state, load_config=lambda: {**client_cfg, "DEVICE_IPS": DEVICE},
                LoonMCPClient=SingleFaultClient, service_state=lambda: "active",
                probe=lambda *_a: "not configured", now=lambda: mid_end,
            ), redirect_stdout(out_bad):
                assert netdiag.cmd_collect(mock.Mock(since=timedelta(minutes=10))) == 0
            bad_report = out_bad.getvalue()
            assert expected_gap in bad_report, (fault_tool, expected_gap, bad_report)
            assert "router-kept.example.com" in bad_report, (fault_tool, bad_report)
            if fault_tool != "loon_status" or isinstance(fault_val, dict):
                assert "tail 16 KiB only" in bad_report, (fault_tool, bad_report)

    with mock.patch.object(netdiag, "LoonMCPClient") as mock_cls:
        mock_cls.return_value.call.return_value = ["not-a-dict"]
        assert "unexpected response" in netdiag.probe_loon_summary(client_cfg)

    # Log parsing inside window and aggregation of repeated errors
    log_text = "\n".join((
        "2026/12/26 09:00:00:100  [Error]  too early error",
        "2026/12/26 10:01:00:100  [Error]  [RuleV2] domain load failed",
        "2026/12/26 10:02:00:200  [Error]  [RuleV2] domain load failed",
        "2026/12/26 10:03:00:300  [Warn]  Net Environment:SecretWiFi IP:192.0.2.60 warn",
        "2026/12/26 10:20:00:000  [Error]  too late error",
    ))
    start = datetime(2026, 12, 26, 10, 0, tzinfo=t0.tzinfo)
    end = start + timedelta(minutes=10)
    parsed_logs = netdiag.parse_loon_log(log_text, start, end)
    assert len(parsed_logs) == 3, parsed_logs
    assert all("SecretWiFi" not in e["detail"] for e in parsed_logs), parsed_logs

    # Full collect integration with mocked LoonMCPClient (both retention=off and retention=on)
    fake_responses = {
        "loon_status": {
            "uptimeSeconds": 3600, "proxyMode": "tun_only", "flowMode": "rule",
            "activeProfile": "proxy-config.conf",
            "traffic": {"directBytes": 10 * 1024 * 1024, "proxyBytes": 0},
            "connections": {"total": 100, "direct": 95, "proxy": 0, "reject": 5},
        },
        "loon_memory": {"usedBytes": 20 * 1024 * 1024, "peakBytes": 25 * 1024 * 1024, "availableBytes": 30 * 1024 * 1024},
        "loon_dns_status": {"ipMode": "dual", "ssidServers": ["system"], "fallback": True},
        "loon_rule_stats": {"count": 236000},
        "loon_request_status": {"accessAllowed": True, "retentionEnabled": True},
        "loon_log_get": {"content": log_text},
        "loon_request_stats": {"total": 42},
        "loon_request_top": lambda a: (
            {"items": [{"key": "ads.example.com", "count": 5}]}
            if a.get("status") == ["rejected"]
            else {"items": [{"key": "api.example.com", "count": 12, "failed": 1, "rejected": 0, "downloadBytes": 2 * 1024 * 1024}]}
        ),
        "loon_request_routing": {"items": []},
        "loon_request_list": {"items": [{"host": "api.example.com", "status": "failed", "policyPath": "DIRECT", "error": "timeout"}]},
    }

    class FakeClient:
        def __init__(self, _cfg):
            pass

        def call(self, tool, arguments=None, timeout=8):
            val = fake_responses[tool]
            return val(arguments or {}) if callable(val) else val

    cfg = {
        "DEVICE_IPS": DEVICE,
        "LOON_MCP_URL": "http://192.0.2.60:9270/mcp",
        "LOON_MCP_TOKEN": "A1b2C3d4E5f6G7h8I9j0K1l2M3n4",
    }
    with tempfile.TemporaryDirectory() as tmp:
        state = Path(tmp)
        rec = state / "records" / start.strftime("%Y-%m-%d")
        rec.mkdir(parents=True)
        (rec / "router.jsonl").write_text(
            '{"t": "%s", "level": "info", "payload": "[TCP] %s:1234 --> api.example.com:443 match RuleSet(Dev) using DIRECT"}\n'
            % ((start + timedelta(minutes=1)).isoformat(), DEVICE),
            encoding="utf-8",
        )
        out = io.StringIO()
        with mock.patch.multiple(
            netdiag, STATE=state, load_config=lambda: cfg, LoonMCPClient=FakeClient,
            service_state=lambda: "active", probe=lambda *_a: "not configured", now=lambda: end,
        ), redirect_stdout(out):
            assert netdiag.cmd_collect(mock.Mock(since=timedelta(minutes=10))) == 0
        report = out.getvalue()
        for needle in (
            "Loon MCP: reachable (mode=rule, tun_only, retention=on)",
            "## Loon summary",
            "2x [RuleV2] domain load failed",
            "## Loon top domains in window (1)",
            "## Loon rejected in window (1",
            "## Hosts seen by both Loon and the router (1)",
            "api.example.com",
        ):
            assert needle in report, (needle, report)
        assert "SecretWiFi" not in report and "too early" not in report and "too late" not in report, report

        # Retention off still succeeds and reports retention=off cleanly
        fake_responses["loon_request_status"] = {"accessAllowed": True, "retentionEnabled": False}
        out2 = io.StringIO()
        with mock.patch.multiple(
            netdiag, STATE=state, load_config=lambda: cfg, LoonMCPClient=FakeClient,
            service_state=lambda: "active", probe=lambda *_a: "not configured", now=lambda: end,
        ), redirect_stdout(out2):
            assert netdiag.cmd_collect(mock.Mock(since=timedelta(minutes=10))) == 0
        report2 = out2.getvalue()
        assert "retention=off" in report2 and "## Loon summary" in report2, report2
        assert "## Loon top domains" not in report2, report2


if __name__ == "__main__":
    raise SystemExit(main())
