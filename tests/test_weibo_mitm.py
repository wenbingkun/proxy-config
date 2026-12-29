#!/usr/bin/env python3
"""Prove finite coverage of the dedicated Weibo MitM host lists."""
from pathlib import Path
from re import _parser as parser, _constants as c
import re

ROOT = Path(__file__).resolve().parents[1]
QX_HOSTS = {
    'api.weibo.cn', 'api.weibo.com', 'mapi.weibo.cn', 'mapi.weibo.com',
    'bootpreload.uve.weibo.com', 'bootrealtime.uve.weibo.com',
    'sdkapp.uve.weibo.com', 'wbapp.uve.weibo.com',
    'new.vip.weibo.cn', 'new.vip.weibo.com', 'weibointl.api.weibo.cn',
}
OTHER_HOSTS = QX_HOSTS | {'api-cloudim.api.weibo.com', 'card.weibo.com',
                         'weibo.com', 'weibointl.api.weibo.com'}


def expand(tokens):
    """Expand only finite literal host regexes; fail on wildcards or unknown syntax."""
    result = ['']
    for op, arg in tokens:
        if op == c.LITERAL:
            parts = [chr(arg)]
        elif op == c.SUBPATTERN:
            parts = expand(arg[-1])
        elif op == c.BRANCH:
            parts = [p for branch in arg[1] for p in expand(branch)]
        elif op == c.MAX_REPEAT and arg[:2] == (0, 1):
            parts = [''] + expand(arg[2])
        else:
            raise ValueError(f'host coverage cannot be proven: {op} {arg}')
        result = [a + b for a in result for b in parts]
    return result


LOON_REWRITE_RE = re.compile(r'^(?:request|response) if (?:[^{}\n]*&& )?\$\{url\} ~= /(.+)/i then .+$')
LOON_SCRIPT_RE = re.compile(r'^(?:request|response) if (?:[^{}\n]*&& )?\$\{url\} ~= /(.+)/i then script\("[^"]+"\) with .+$')
LOON_RULE_NON_URL_RE = re.compile(r'^(?:DOMAIN|DOMAIN-SUFFIX)\s*,')
LOON_RULE_URL_RE = re.compile(r'^URL-REGEX\s*,\s*([^,\s]+)\s*,\s*[^,\s]+$')


def has_unescaped_slash(pattern: str) -> bool:
    for match in re.finditer(r'/', pattern):
        pos = match.start() - 1
        backslashes = 0
        while pos >= 0 and pattern[pos] == '\\':
            backslashes += 1
            pos -= 1
        if backslashes % 2 == 0:
            return True
    return False


def extract_host_from_regex(raw_regex: str) -> str:
    assert re.match(r'\^https?\??:', raw_regex), f'unanchored or non-HTTP URL regex: {raw_regex}'
    unescaped = raw_regex.replace(r'\/', '/')
    # Top-level alternation (e.g. `^https://a.test/x|^https://evil.test/y`) would bypass prefix host slicing.
    assert not any(op == c.BRANCH for op, _ in parser.parse(unescaped, 0)), f'unbounded top-level branch in URL regex: {raw_regex}'
    parts = unescaped.split('/', 3)
    assert len(parts) >= 3 and parts[2], f'cannot extract host from URL regex: {raw_regex}'
    return parts[2].removesuffix('(')


def check_loon_plugin_coverage(text, expected):
    declared = set()
    covered = set()
    count = 0
    section = ''
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith('#'):
            continue
        if line.startswith('[') and line.endswith(']'):
            section = line[1:-1].upper()
            continue
        if section == 'MITM':
            assert line.startswith('hostname ='), f'unexpected [MITM] line: {line}'
            declared.update(h.strip() for h in line.split('=', 1)[1].replace('%APPEND%', '').split(',') if h.strip())
        elif section == 'RULE':
            if LOON_RULE_NON_URL_RE.match(line):
                continue
            m = LOON_RULE_URL_RE.fullmatch(line)
            assert m, f'unhandled [Rule] line: {line}'
            covered.update(expand(parser.parse(extract_host_from_regex(m.group(1)), 0)))
            count += 1
        elif section in ('REWRITE', 'SCRIPT'):
            regex_re = LOON_REWRITE_RE if section == 'REWRITE' else LOON_SCRIPT_RE
            m = regex_re.fullmatch(line)
            assert m, f'unhandled [{section}] line: {line}'
            raw_regex = m.group(1)
            assert not has_unescaped_slash(raw_regex), f'unescaped slash in [{section}] regex: {raw_regex}'
            covered.update(expand(parser.parse(extract_host_from_regex(raw_regex), 0)))
            count += 1
        elif section == 'ARGUMENT':
            continue
        else:
            raise AssertionError(f'unexpected section [{section}] line: {line}')
    assert count > 20
    assert covered == expected, (covered, expected)
    assert declared == covered, (declared, covered)
    assert not any('*' in h or '?' in h for h in declared)
    assert not {'passport.weibo.cn', 'passport.weibo.com', 'login.weibo.cn'} & declared


def check_coverage(text, expected, is_loon_plugin=False):
    if is_loon_plugin:
        check_loon_plugin_coverage(text, expected)
        return
    declared = set()
    covered = set()
    count = 0
    for line in text.splitlines():
        if line.startswith('#'):
            continue
        if line.startswith('hostname ='):
            declared.update(h.strip() for h in line.split('=', 1)[1].replace('%APPEND%', '').split(','))
        if '^http' not in line:
            continue
        match = re.search(r'\^https?[^:]*:', line)
        assert match, f'unhandled URL rule: {line}'
        pattern = line[match.start():].split(' ', 1)[0].rstrip('",').replace(r'\/', '/')
        host = pattern.split('/', 3)[2].removesuffix('(')
        covered.update(expand(parser.parse(host, 0)))
        count += 1
    assert count > 20
    assert covered == expected, (covered, expected)
    assert declared == covered, (declared, covered)
    assert not any('*' in h or '?' in h for h in declared)
    assert not {'passport.weibo.cn', 'passport.weibo.com', 'login.weibo.cn'} & declared


def main():
    for file, expected in (
        ('quantumultx/rewrite/fmz200-Weibo.snippet', QX_HOSTS),
        ('loon/plugins/Weibo.plugin', OTHER_HOSTS),
        ('surge/modules/converted/Weibo.sgmodule', OTHER_HOSTS),
        ('surge/modules/rewrite/weibo.sgmodule', OTHER_HOSTS),
    ):
        is_loon = file.endswith('.plugin')
        text = (ROOT / file).read_text()
        check_coverage(text, expected, is_loon_plugin=is_loon)
        mutations = [
            re.sub(r'(?m)^(hostname =.*)api\.weibo\.cn, ', r'\1', text, count=1),
            re.sub(r'(?m)^hostname =', 'hostname = *.weibo.cn,', text, count=1),
        ]
        if is_loon:
            light_skin_line = next(l for l in text.splitlines() if 'light_skin' in l and l.startswith('response if '))
            mutations.extend([
                # Anchored modern passport.weibo.cn appended to [Rewrite]
                text.replace(
                    '[Rewrite]\n',
                    '[Rewrite]\nrequest if ${url} ~= /^https:\\/\\/passport\\.weibo\\.cn\\/login/i then reject(404)\n',
                    1,
                ),
                # Unanchored modern passport.weibo.cn replacing an existing script line (same total line count)
                text.replace(
                    light_skin_line,
                    'response if ${url} ~= /https:\\/\\/passport\\.weibo\\.cn\\/login/i then script("https://example.com/a.js") with requires_body=true, timeout=60, tag="bad"',
                    1,
                ),
                # Missing URL condition in [Script]
                text.replace(
                    light_skin_line,
                    'response if true then script("https://example.com/a.js") with requires_body=true, timeout=60, tag="bad"',
                    1,
                ),
                # Unparseable active line in [Rewrite]
                text.replace('[Rewrite]\n', '[Rewrite]\ngarbage active line\n', 1),
                # Anchored undeclared host replacing an existing script line (same total line count)
                text.replace(
                    light_skin_line,
                    'response if ${url} ~= /^https:\\/\\/passport\\.weibo\\.cn\\/login/i then script("https://example.com/a.js") with requires_body=true, timeout=60, tag="bad"',
                    1,
                ),
                # Top-level alternation appending an undeclared host to a [Rule] URL-REGEX
                text.replace(
                    r'URL-REGEX, ^https?:\/\/api-cloudim\.api\.weibo\.com\/v1\/log\/, REJECT-DROP',
                    r'URL-REGEX, ^https?:\/\/api-cloudim\.api\.weibo\.com\/v1\/log\/|^https:\/\/passport\.weibo\.cn\/login, REJECT-DROP',
                    1,
                ),
                # Top-level alternation appending an undeclared host to a [Rewrite] regex
                text.replace(
                    r'request if ${url} ~= /^https?:\/\/m?api\.weibo\.c(n|om)\/2\/push\/info\?/i then reject(404)',
                    r'request if ${url} ~= /^https?:\/\/m?api\.weibo\.c(n|om)\/2\/push\/info\?|^https:\/\/passport\.weibo\.cn\/login/i then reject(404)',
                    1,
                ),
            ])
        else:
            mutations.append(text + '\n^https:\\/\\/passport\\.weibo\\.cn/login url reject\n')
        for broken in mutations:
            assert broken != text, f'no-op coverage mutation for {file}'
            try:
                check_coverage(broken, expected, is_loon_plugin=is_loon)
            except (AssertionError, ValueError):
                continue
            raise AssertionError(f'coverage mutation accepted: {file}')
    try:
        expand(parser.parse(r'.*\.weibo\.cn', 0))
    except ValueError:
        pass
    else:
        raise AssertionError('unbounded host regex accepted')
    print('Weibo MitM coverage and negative mutations passed.')


if __name__ == '__main__':
    main()
