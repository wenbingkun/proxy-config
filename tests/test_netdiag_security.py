#!/usr/bin/env python3
"""API output, fallback, transport and recorder failure security contracts."""
import io
import json
from pathlib import Path
import sys
import tempfile
import urllib.error
from contextlib import redirect_stdout
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import netdiag as n

KEY = 'A1b2C3d4E5f6G7h8I9j0K1l2M3n4'


def main():
    for key in ('', 'examplekey', 'set-your-secret', 'a' * 40, 'REPLACE_WITH_RANDOM_KEY', 'REPLACE_WITH_RANDOM_KEY_0123456789'):
        try: n.surge_headers({'SURGE_KEY': key})
        except ValueError: pass
        else: raise AssertionError('weak key accepted')
    assert n.surge_headers({'SURGE_KEY': KEY}) == {'X-Key': KEY}
    cfg = {'SURGE_API': 'http://lan', 'SURGE_API_USB': 'http://usb', 'SURGE_KEY': KEY}
    for code in (401, 403, 502, 503):
        n._surge_last.clear()
        calls = []
        def get(url, *_args):
            calls.append(url)
            if url.startswith('http://lan'):
                raise urllib.error.HTTPError(url, code, 'synthetic', {}, None)
            return {'ok': True}
        with patch.object(n, 'http_get', side_effect=get):
            try: result = n.api_get(cfg, 'surge', '/v1/rules')
            except urllib.error.HTTPError:
                assert code in (401, 403) and len(calls) == 1
            else: assert code in (502, 503) and result['ok'] and len(calls) == 2
    raw = {'rules': ['SUBNET,SSID:"Synthetic Home, WiFi",DIRECT', {'notes': ['SUBNET SSID:Synthetic Home (module)']}], 'number': 3, 'flag': True, 'key': KEY}
    out = io.StringIO()
    with patch.object(n, 'load_config', return_value=cfg), patch.object(n, 'api_get', return_value=raw), redirect_stdout(out):
        n.cmd_get(Mock(source='surge', path='/v1/rules'))
    parsed = json.loads(out.getvalue())
    assert parsed['number'] == 3 and parsed['flag'] is True and 'Synthetic Home' not in out.getvalue() and KEY not in out.getvalue()
    # Inspect the real opener's proxy map; setting an environment proxy cannot change it.
    captured = []
    original = n.urllib.request.build_opener
    def opener(*handlers):
        captured.extend(handlers)
        return original(*handlers)
    with patch.dict(n.os.environ, {'http_proxy': 'http://proxy.invalid:9999', 'HTTP_PROXY': 'http://proxy.invalid:9999'}), \
            patch.object(n.urllib.request, 'build_opener', side_effect=opener), \
            patch.object(n.urllib.request.OpenerDirector, 'open', side_effect=RuntimeError('stop before network')):
        try: n.http_get('http://lan/v1/rules', {'X-Key': KEY})
        except RuntimeError: pass
    assert any(isinstance(h, n.urllib.request.ProxyHandler) and h.proxies == {} for h in captured)
    # A worker that returns instead of recording cannot leave the service apparently alive.
    with tempfile.TemporaryDirectory() as directory, patch.object(n, 'STATE', Path(directory)), \
            patch.object(n, 'load_config', return_value=cfg), patch.object(n, 'record_surge', return_value=None):
        try: n.cmd_record(None)
        except RuntimeError as exc: assert 'worker exited' in str(exc)
        else: raise AssertionError('dead worker hidden')

    # Secret config file must be owner-only (0600); group/world permissions must be refused.
    with tempfile.TemporaryDirectory() as directory:
        base = Path(directory)
        env_file = base / 'env'
        env_file.write_text('ROUTER_API=http://192.0.2.1:9999\n', encoding='utf-8')
        for bad_mode in (0o644, 0o640, 0o604):
            env_file.chmod(bad_mode)
            with patch.object(n, 'CONFIG', env_file):
                try:
                    n.load_config()
                except PermissionError as exc:
                    assert 'chmod 600' in str(exc), exc
                else:
                    raise AssertionError(f'overly open config mode {oct(bad_mode)} accepted')
        env_file.chmod(0o600)
        with patch.object(n, 'CONFIG', env_file):
            assert n.load_config()['ROUTER_API'] == 'http://192.0.2.1:9999'

        # Non-regular config file (e.g. FIFO with no writer) must fail immediately without blocking.
        fifo_path = base / 'env.fifo'
        n.os.mkfifo(fifo_path, 0o600)
        with patch.object(n, 'CONFIG', fifo_path):
            try:
                n.load_config()
            except PermissionError as exc:
                assert 'regular file' in str(exc), exc
            else:
                raise AssertionError('FIFO config path accepted')

        # PYMOBILEDEVICE3 validation must reject injection/non-executable paths before writing any unit.
        fake_home = base / 'home'
        fake_home.mkdir()
        good_bin = base / 'pymobiledevice3'
        good_bin.write_text('#!/bin/sh\nexit 0\n', encoding='utf-8')
        good_bin.chmod(0o755)
        non_exec = base / 'non_exec'
        non_exec.write_text('#!/bin/sh\nexit 0\n', encoding='utf-8')
        non_exec.chmod(0o644)
        bad_paths = (
            'relative/pymobiledevice3',
            f'{good_bin} --extra',
            f'{good_bin}\nExecStartPost=/bin/sh',
            f'{base}/%n/pymobiledevice3',
            f'{base}/$HOME/pymobiledevice3',
            f'{base}/back\\slash',
            f'{base}/single\'quote',
            f'{base}/double"quote',
            f'{base}/semi;colon',
            str(base / 'missing'),
            str(non_exec),
        )
        for bad in bad_paths:
            bad_cfg = {'SURGE_API_USB': 'http://127.0.0.1:16171', 'PYMOBILEDEVICE3': bad}
            with patch.object(n, 'load_config', return_value=bad_cfg), \
                    patch.object(Path, 'home', return_value=fake_home), \
                    patch.object(n.subprocess, 'run') as mock_run:
                try:
                    n.cmd_install_service(None)
                except ValueError:
                    pass
                else:
                    raise AssertionError(f'unsafe PYMOBILEDEVICE3 accepted: {bad!r}')
                assert not (fake_home / '.config/systemd/user' / n.SERVICE).exists(), bad
                assert not (fake_home / '.config/systemd/user' / n.USB_SERVICE).exists(), bad
                assert mock_run.call_count == 0, bad

        # Valid symlinked executable passes validation and writes both units.
        symlink_bin = base / 'pymd-link'
        symlink_bin.symlink_to(good_bin)
        good_cfg = {'SURGE_API_USB': 'http://127.0.0.1:16171', 'PYMOBILEDEVICE3': str(symlink_bin)}
        with patch.object(n, 'load_config', return_value=good_cfg), \
                patch.object(Path, 'home', return_value=fake_home), \
                patch.object(n.subprocess, 'run') as mock_run:
            assert n.cmd_install_service(None) == 0
            assert (fake_home / '.config/systemd/user' / n.SERVICE).is_file()
            usb_text = (fake_home / '.config/systemd/user' / n.USB_SERVICE).read_text(encoding='utf-8')
            assert f'ExecStart={symlink_bin} usbmux forward 16171 6171' in usb_text
            assert mock_run.call_count == 5

    # Loon MCP security contracts: strong token required, strict read-only allowlist,
    # resolve=true refused (zero active DNS probes), token & SSID redacted, env proxy bypassed.
    for bad_token in ('', 'short', 'example-token-012345678901', 'a' * 32, 'REPLACE_WITH_RANDOM_KEY_0123456789'):
        try:
            n.loon_headers({'LOON_MCP_TOKEN': bad_token})
        except ValueError:
            pass
        else:
            raise AssertionError(f'weak LOON_MCP_TOKEN accepted: {bad_token!r}')
    lh = n.loon_headers({'LOON_MCP_TOKEN': KEY})
    assert lh['Authorization'] == f'Bearer {KEY}' and 'text/event-stream' in lh['Accept']

    for forbidden_tool in (
        'loon_benchmark_group', 'loon_benchmark_node', 'loon_benchmark_udp',
        'loon_dns_benchmark', 'loon_dns_query', 'loon_dns_cache_clear',
        'loon_script_run', 'loon_script_switch', 'loon_request_curl', 'loon_request_enable',
        'loon_request_get', 'loon_request_trace', 'loon_profile_get', 'loon_policy_get',
        'loon_capture_start', 'loon_capture_body', 'loon_capture_export',
        'loon_mitm_switch', 'loon_mode_switch', 'loon_rule_add', 'loon_general_update',
    ):
        try:
            n.validate_loon_call(forbidden_tool, {})
        except ValueError:
            pass
        else:
            raise AssertionError(f'non-readonly or sensitive Loon tool allowed: {forbidden_tool}')

    for bad_match in (
        ('loon_rule_match', {'host': 'example.com', 'resolve': True}),
        ('loon_rule_match', {'host': 'example.com', 'Resolve': True}),
        ('loon_rule_match', {'host': 'example.com', 'resolve': None}),
        ('loon_rule_match', {'host': 'example.com', 'resolve': 'false'}),
        ('loon_rule_match_batch', {'requests': [{'host': 'example.com', 'resolve': True}]}),
        ('loon_rule_match_batch', {'requests': [{'host': 'example.com', 'Resolve': False}]}),
        ('loon_rule_match_batch', {'requests': 'not-a-list'}),
        ('loon_rule_match_batch', {'resolve': True, 'requests': [{'host': 'example.com'}]}),
    ):
        try:
            n.validate_loon_call(*bad_match)
        except ValueError:
            pass
        else:
            raise AssertionError(f'active DNS probe or malformed match accepted: {bad_match}')
    assert n.validate_loon_call('loon_rule_match', {'host': 'example.com', 'resolve': False}) == {
        'host': 'example.com', 'resolve': False
    }

    loon_cfg = {'LOON_MCP_URL': 'http://192.0.2.60:9270/mcp', 'LOON_MCP_TOKEN': KEY}
    out_loon = io.StringIO()
    with patch.object(n, 'load_config', return_value=loon_cfg), \
            patch.object(n, 'loon_call', return_value={'log': f'Net Environment:PrivateHome IP:192.0.2.60 leaked {KEY}'}), \
            redirect_stdout(out_loon):
        rc = n.cmd_get(Mock(source='loon', path='loon_status', tool_args='{}'))
    assert rc == 0 and 'PrivateHome' not in out_loon.getvalue() and KEY not in out_loon.getvalue()
    assert 'Net Environment:<home> IP:192.0.2.60' in out_loon.getvalue()

    # MCP error echoed through cmd_get must be caught and redacted on stderr (no uncaught secret leak).
    err_buf = io.StringIO()
    with patch.object(n, 'load_config', return_value=loon_cfg), \
            patch.object(n, 'loon_call', side_effect=n.LoonMCPError(f'bad auth {KEY} Net Environment:PrivateHome IP:192.0.2.60')), \
            patch.object(sys, 'stderr', err_buf):
        assert n.cmd_get(Mock(source='loon', path='loon_status', tool_args=None)) == 1
    assert KEY not in err_buf.getvalue() and 'PrivateHome' not in err_buf.getvalue() and '<key>' in err_buf.getvalue()

    # Saved collect files and final report must redact both SSID and echoed token on success and error paths.
    class LeakyLoonClient:
        def __init__(self, _cfg):
            pass

        def call(self, tool, arguments=None, timeout=8):
            if tool == 'loon_status':
                return {'flowMode': 'rule', 'proxyMode': 'tun_only'}
            if tool == 'loon_log_get':
                return {'content': f'2026/12/26 10:00:00:000  [Base]  Net Environment:PrivateHome IP:192.0.2.60 {KEY}'}
            if tool == 'loon_dns_status':
                raise n.LoonMCPError(f'upstream echo {KEY} SSID:PrivateHome')
            return {}

    with tempfile.TemporaryDirectory() as directory:
        state_dir = Path(directory)
        out_collect = io.StringIO()
        with patch.multiple(
            n, STATE=state_dir, load_config=lambda: {**loon_cfg, 'DEVICE_IPS': '192.0.2.60'},
            LoonMCPClient=LeakyLoonClient, service_state=lambda: 'active',
            probe=lambda *_a: 'not configured',
        ), redirect_stdout(out_collect):
            assert n.cmd_collect(Mock(since=n.timedelta(minutes=5))) == 0
        sessions = list((state_dir / 'sessions').iterdir())
        assert len(sessions) == 1
        log_saved = (sessions[0] / 'loon-log-tail.json').read_text(encoding='utf-8')
        dns_saved = (sessions[0] / 'loon-dns.json').read_text(encoding='utf-8')
        report_text = out_collect.getvalue()
        for blob in (log_saved, dns_saved, report_text):
            assert KEY not in blob and 'PrivateHome' not in blob, blob
        assert '<key>' in dns_saved and '<key>' in report_text and 'Net Environment:<home>' in log_saved

    # cmd_status success path must also redact token and SSID echoed in Loon status fields.
    class LeakyStatusClient:
        def __init__(self, _cfg):
            pass

        def call(self, tool, arguments=None, timeout=8):
            if tool == 'loon_status':
                return {'flowMode': f'rule-{KEY}', 'proxyMode': 'Net Environment:PrivateHome IP:192.0.2.60'}
            if tool == 'loon_request_status':
                return {'retentionEnabled': False}
            if tool == 'loon_memory':
                return {'usedBytes': 1024 * 1024}
            return {}

    out_status = io.StringIO()
    with patch.multiple(
        n, load_config=lambda: loon_cfg, LoonMCPClient=LeakyStatusClient,
        service_state=lambda: 'active', probe=lambda *_a: 'not configured', last_status=lambda *_a: None,
    ), redirect_stdout(out_status):
        assert n.cmd_status(None) == 0
    assert KEY not in out_status.getvalue() and 'PrivateHome' not in out_status.getvalue()
    assert '<key>' in out_status.getvalue() and 'Net Environment:<home>' in out_status.getvalue()

    # Forbidden tool via cmd_get fails cleanly with exit code 2 without touching network.
    with patch.object(n, 'load_config', return_value=loon_cfg), \
            patch.object(n, 'api_open', side_effect=AssertionError('must not hit network')):
        assert n.cmd_get(Mock(source='loon', path='loon_benchmark_group', tool_args=None)) == 2
        assert n.cmd_get(Mock(source='loon', path='loon_rule_match', tool_args='{"host":"a.com","resolve":true}')) == 2
        assert n.cmd_get(Mock(source='router', path='/version', tool_args='{}')) == 2

    # HTTP 302 redirect on Loon MCP must be refused without making a second request (no auth header forwarding).
    redirect_calls = []

    class RedirectHTTPHandler(n.urllib.request.HTTPHandler):
        def http_open(self, req):
            redirect_calls.append((req.full_url, dict(req.header_items())))
            import email.message
            hdrs = email.message.Message()
            hdrs['Location'] = 'http://evil.invalid/steal'
            resp = n.urllib.response.addinfourl(io.BytesIO(b''), hdrs, req.full_url, code=302)
            resp.msg = 'Found'
            return resp

    orig_build = n.urllib.request.build_opener
    with patch.object(n.urllib.request, 'build_opener', side_effect=lambda *h: orig_build(RedirectHTTPHandler(), *h)):
        try:
            n.loon_call(loon_cfg, 'loon_status')
        except urllib.error.HTTPError as exc:
            assert exc.code == 302 and len(redirect_calls) == 1, (exc.code, redirect_calls)
        else:
            raise AssertionError('302 redirect was followed for Loon MCP')

    # LoonMCPClient must bypass environment proxies just like http_get.
    captured_loon = []
    def opener_loon(*handlers):
        captured_loon.extend(handlers)
        return original(*handlers)
    with patch.dict(n.os.environ, {'http_proxy': 'http://proxy.invalid:9999', 'HTTP_PROXY': 'http://proxy.invalid:9999'}), \
            patch.object(n.urllib.request, 'build_opener', side_effect=opener_loon), \
            patch.object(n.urllib.request.OpenerDirector, 'open', side_effect=RuntimeError('stop before network')):
        try:
            n.loon_call(loon_cfg, 'loon_status')
        except RuntimeError:
            pass
    assert any(isinstance(h, n.urllib.request.ProxyHandler) and h.proxies == {} for h in captured_loon)

    print('Netdiag security cases passed.')


if __name__ == '__main__':
    main()
