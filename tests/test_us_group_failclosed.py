#!/usr/bin/env python3
"""Offline regression contracts for US two-tier fallback fail-closed (REJECT),
Sub2 strict isolation, high-multiplier exclusion regex, and AI group/rule guards.
"""
from __future__ import annotations

import copy
import re
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import build_router_config  # noqa: E402

MIHOMO_CONFIGS = (
    ("mihomo/verge/config.yaml", True),
    ("mihomo/verge/config-single.yaml", False),
    ("mihomo/shellcrash/config-router.template.yaml", True),
    ("mihomo/shellcrash/config-router-single.template.yaml", False),
)

US_GROUP = "🇺🇸 美国节点"
US_SUB1_CHILD = "🇺🇸 美国 · Sub1自动"
US_SUB2_CHILD = "🇺🇸 美国 · Sub2兜底"
GLOBAL_GROUP = "GLOBAL"
AI_GROUP = "🤖 人工智能"
EXPECTED_TEST_URL = "https://www.gstatic.com/generate_204"
EXPECTED_US_FILTER = r"(?i)美国|美國|(^|[^a-z])(us|usa|united ?states)([^a-z]|$)"
EXPECTED_HIGH_MULTIPLIER_RE = (
    r"(?:(?:^|[^0-9０-９.．])[0０]*(?:[2-9２-９][0-9０-９]*(?:[.．][0-9０-９]+)?"
    r"|[1１][0-9０-９]+(?:[.．][0-9０-９]+)?|[1１][.．][0０]*[1-9１-９][0-9０-９]*)"
    r"\s*(?:[xXｘＸ×](?:[^m]|m(?:[^l]|$)|$)|倍)"
    r"|(?:^|[^A-Za-z0-9０-９])(?:×\s*[0０]*(?:[2-9２-９][0-9０-９]*(?:[.．][0-9０-９]+)?"
    r"|[1１][0-9０-９]+(?:[.．][0-9０-９]+)?|[1１][.．][0０]*[1-9１-９][0-9０-９]*)(?:[^0-9０-９]|$)"
    r"|[xXｘＸ]\s*[0０]*(?:[2-9２-９](?:[.．][0-9０-９]+)?"
    r"|[1１][.．][0０]*[1-9１-９][0-9０-９]*|[1-579１-５７９][0-9０-９](?:[.．][0-9０-９]+)?"
    r"|[6６][0-35-9０-３５-９](?:[.．][0-9０-９]+)?|[8８][0-57-9０-５７-９](?:[.．][0-9０-９]+)?"
    r"|(?:[6６][4４]|[8８][6６])[.．][0-9０-９]+|[1-9１-９][0-9０-９][0-9０-９]+(?:[.．][0-9０-９]+)?)(?:[^0-9０-９]|$)"
    r"|[xXｘＸ]\s*[0０]*(?:[6６][4４]|[8８][6６])(?:[-_]?(?:[A-AC-Za-ac-z]|[Bb](?:[^Ii]|$)|[Bb][Ii](?:[^Tt]|$)))))"
)
HIGH_MULTIPLIER_POSITIVES = (
    "[Sub2]🇺🇸 美国-檀香山丨3x US",
    "[Sub2]🇺🇸 美国-圣何塞丨5x US",
    "[Sub2]🇺🇸 美国-家宽 05丨5x US",
    "[Sub2]🇺🇸 美国-星链丨10x US",
    "US Node 1.5x",
    "US Node 1.05x",
    "US Node 2x",
    "US Node 12X",
    "US Node 3×",
    "US Node 5倍",
    "美国 x2",
    "美国 ×2",
    "美国 x1.5",
    "美国 x10",
    "美国 x30",
    "美国 X50",
    "美国 x100",
    "美国 x30USA",
    "美国 x30usa",
    "美国 x64usa",
    "美国 x64USA",
    "美国 x64-usa",
    "美国 x64_usa",
    "美国 x86us",
    "美国 x86-us",
    "美国 x64.5",
    "美国 ×64",
    "美国 64x",
    "美国 2.5XUSA",
    "美国 2.5xusa",
    "美国 2.5xunitedstates",
    "美国 3xus",
    "美国 02x",
    "美国 01.5x",
    "美国 ２x",
    "美国 １．５倍",
)
HIGH_MULTIPLIER_NEGATIVES = (
    "[Sub1]🇭🇰 香港 03 [0.3X]",
    "[Sub1]🇨🇳 台湾 01 [0.3X]",
    "[Sub1]🇺🇸 美国 02",
    "[Sub1]🇺🇸 美国 14 家宽",
    "[Sub2]🇺🇸 美国-洛杉矶 04丨1x US",
    "US Node 0.25x",
    "US Node 0.5倍",
    "US Node 1.0x",
    "US Node 1X",
    "US Node 01x",
    "US Node 01.0x",
    "US Node x1",
    "US Node x0.5",
    "US Node x86",
    "US Node x64",
    "US Node X86",
    "US Node X64",
    "US Node x86_64",
    "US Node x64-bit",
    "US LAX02",
    "US 2xml",
)
EXPECTED_AI_PROXIES = [
    "🇺🇸 美国节点",
    "🇯🇵 日本节点",
    "🇸🇬 狮城节点",
    "🇪🇺 欧洲节点",
    "🌐 故障转移",
]
EXPECTED_US_DIRECT_CONSUMERS = [
    "🌏 全球加速",
    "🎬 流媒体",
    "🌐 社交平台",
    "🤖 人工智能",
    "🎮 游戏平台",
    "👨‍💻 开发服务",
    "🎙️ 商务协作",
    "🛒 电商支付",
    "🍎 苹果服务",
    "🌌 谷歌服务",
    "Ⓜ️ 微软服务",
    "🐟 兜底分流",
]
EXPECTED_BASE_GROUP_ORDER = [
    "🚀 手动切换",
    "🌏 全球加速",
    "🎬 流媒体",
    "📺 哔哩哔哩",
    "🌐 社交平台",
    "🤖 人工智能",
    "🎮 游戏平台",
    "👨‍💻 开发服务",
    "💰 加密货币",
    "🎙️ 商务协作",
    "🛒 电商支付",
    "🍎 苹果服务",
    "🌌 谷歌服务",
    "Ⓜ️ 微软服务",
    "🇨🇳 国内服务",
    "📡 网络测速",
    "🛡️ 安全防护",
    "🐟 兜底分流",
    "♻️ 自动选择",
    "🌐 故障转移",
    "🇭🇰 香港节点",
    "🇨🇳 台湾节点",
    "🇯🇵 日本节点",
    "🇰🇷 韩国节点",
    "🇺🇸 美国节点",
    "🇸🇬 狮城节点",
    "🌏 东南亚节点",
    "🌏 亚洲其他节点",
    "🇪🇺 欧洲节点",
    "🌎 美洲节点",
    "🏝️ 大洋洲节点",
    "🌍 非洲节点",
]
NON_US_SUB1_USE_GROUPS = {
    "🚀 手动切换",
    "♻️ 自动选择",
    "🌐 故障转移",
    "🇭🇰 香港节点",
    "🇨🇳 台湾节点",
    "🇯🇵 日本节点",
    "🇰🇷 韩国节点",
    "🇸🇬 狮城节点",
    "🌏 东南亚节点",
    "🌏 亚洲其他节点",
    "🇪🇺 欧洲节点",
    "🌎 美洲节点",
    "🏝️ 大洋洲节点",
    "🌍 非洲节点",
}


def assert_auto_probe_fields(group: dict, label: str, *, expect_tolerance: bool) -> None:
    name = group["name"]
    expected = {
        "url": EXPECTED_TEST_URL,
        "expected-status": 204,
        "interval": 180,
        "timeout": 3000,
        "max-failed-times": 2,
        "lazy": True,
    }
    if expect_tolerance:
        expected["tolerance"] = 80
    for key, want in expected.items():
        if group.get(key) != want:
            raise AssertionError(f"{label}: {name} expected {key}={want!r}, got {group.get(key)!r}")


def assert_us_failclosed_contract(data: dict, is_dual: bool, label: str) -> None:
    providers = data.get("proxy-providers")
    if not isinstance(providers, dict):
        raise AssertionError(f"{label}: missing proxy-providers mapping")

    sub1 = providers.get("Sub")
    if not isinstance(sub1, dict):
        raise AssertionError(f"{label}: missing Sub provider")
    expected_provider_hc = {"enable": False, "timeout": 3000}
    if sub1.get("health-check") != expected_provider_hc:
        raise AssertionError(
            f"{label}: Sub health-check must delegate scheduling to lazy 180s groups while pinning timeout=3000: "
            f"{sub1.get('health-check')!r} != {expected_provider_hc!r}"
        )

    if is_dual:
        sub2 = providers.get("Sub2")
        if not isinstance(sub2, dict):
            raise AssertionError(f"{label}: missing Sub2 provider")
        if sub2.get("health-check") != expected_provider_hc:
            raise AssertionError(
                f"{label}: Sub2 provider health-check must disable bulk probing and pin timeout=3000, "
                f"got {sub2.get('health-check')!r}"
            )
        sub2_excl = sub2.get("exclude-filter") or ""
        if EXPECTED_HIGH_MULTIPLIER_RE not in sub2_excl:
            raise AssertionError(f"{label}: Sub2 provider exclude-filter must exclude high-multiplier nodes")
        sub2_excl_re = re.compile(sub2_excl)
        for sample in HIGH_MULTIPLIER_POSITIVES + ("剩余流量：100GB", "套餐到期：2026-12-31"):
            if not sub2_excl_re.search(sample):
                raise AssertionError(f"{label}: Sub2 provider exclude-filter missed {sample!r}")
        for sample in HIGH_MULTIPLIER_NEGATIVES:
            if sub2_excl_re.search(sample):
                raise AssertionError(f"{label}: Sub2 provider exclude-filter falsely matched {sample!r}")
    else:
        if "Sub2" in providers:
            raise AssertionError(f"{label}: single-subscription config must not define Sub2 provider")

    groups = data.get("proxy-groups")
    if not isinstance(groups, list):
        raise AssertionError(f"{label}: missing proxy-groups list")

    expected_order = (
        EXPECTED_BASE_GROUP_ORDER + [US_SUB1_CHILD, US_SUB2_CHILD, GLOBAL_GROUP]
        if is_dual
        else EXPECTED_BASE_GROUP_ORDER + [US_SUB1_CHILD, GLOBAL_GROUP]
    )
    names = [g.get("name") for g in groups if isinstance(g, dict)]
    if names != expected_order:
        raise AssertionError(f"{label}: proxy-group names/order changed: {names}")

    by_name = {g["name"]: g for g in groups}

    # Explicit GLOBAL group must keep DIRECT first (matching Mihomo's default), hide the two US child groups,
    # and never pull providers directly.
    global_group = by_name[GLOBAL_GROUP]
    expected_global_proxies = ["DIRECT"] + EXPECTED_BASE_GROUP_ORDER + ["REJECT"]
    if global_group.get("type") != "select" or global_group.get("proxies") != expected_global_proxies:
        raise AssertionError(f"{label}: explicit {GLOBAL_GROUP} group mismatch: {global_group!r}")
    if "use" in global_group:
        raise AssertionError(f"{label}: {GLOBAL_GROUP} must not reference providers via 'use'")

    # 1. Outer US fallback group contract (Sub1 primary -> Sub2 1x backup in dual mode)
    us = by_name[US_GROUP]
    if us.get("type") != "fallback":
        raise AssertionError(f"{label}: {US_GROUP} type must be 'fallback', got {us.get('type')!r}")
    expected_us_proxies = [US_SUB1_CHILD, US_SUB2_CHILD] if is_dual else [US_SUB1_CHILD]
    if us.get("proxies") != expected_us_proxies:
        raise AssertionError(
            f"{label}: {US_GROUP} proxies mismatch: {us.get('proxies')!r} != {expected_us_proxies!r}"
        )
    if "use" in us:
        raise AssertionError(f"{label}: {US_GROUP} must delegate providers to hidden child groups")
    assert_auto_probe_fields(us, label, expect_tolerance=False)

    # 2. Hidden US child url-test groups (fail-closed static REJECT first)
    us_sub1 = by_name[US_SUB1_CHILD]
    if us_sub1.get("type") != "url-test" or us_sub1.get("hidden") is not True:
        raise AssertionError(f"{label}: {US_SUB1_CHILD} must be a hidden url-test group")
    if us_sub1.get("proxies") != ["REJECT"]:
        raise AssertionError(
            f"{label}: {US_SUB1_CHILD} must set static proxies=['REJECT'] only, got {us_sub1.get('proxies')!r}"
        )
    if us_sub1.get("use") != ["Sub"]:
        raise AssertionError(f"{label}: {US_SUB1_CHILD} must use ['Sub'], got {us_sub1.get('use')!r}")
    if us_sub1.get("filter") != EXPECTED_US_FILTER:
        raise AssertionError(f"{label}: {US_SUB1_CHILD} filter regex changed")
    assert_auto_probe_fields(us_sub1, label, expect_tolerance=True)

    if is_dual:
        us_sub2 = by_name[US_SUB2_CHILD]
        if us_sub2.get("type") != "url-test" or us_sub2.get("hidden") is not True:
            raise AssertionError(f"{label}: {US_SUB2_CHILD} must be a hidden url-test group")
        if us_sub2.get("proxies") != ["REJECT"]:
            raise AssertionError(
                f"{label}: {US_SUB2_CHILD} must set static proxies=['REJECT'] only, got {us_sub2.get('proxies')!r}"
            )
        if us_sub2.get("use") != ["Sub2"]:
            raise AssertionError(f"{label}: {US_SUB2_CHILD} must use ['Sub2'], got {us_sub2.get('use')!r}")
        if us_sub2.get("filter") != EXPECTED_US_FILTER:
            raise AssertionError(f"{label}: {US_SUB2_CHILD} filter regex changed")
        if us_sub2.get("exclude-filter") != EXPECTED_HIGH_MULTIPLIER_RE:
            raise AssertionError(f"{label}: {US_SUB2_CHILD} exclude-filter changed")
        assert_auto_probe_fields(us_sub2, label, expect_tolerance=True)

    # 3. Sub2 strict isolation & probe tuning across all non-US provider groups
    for g in groups:
        gname = g["name"]
        for implicit_key in ("include-all", "include-all-proxies", "include-all-providers"):
            if g.get(implicit_key):
                raise AssertionError(
                    f"{label}: {gname!r} must not set {implicit_key} (could implicitly pull Sub2)"
                )
        use = g.get("use") or []
        if gname == US_SUB2_CHILD:
            continue
        if "Sub2" in use:
            raise AssertionError(f"{label}: Sub2 leaked into non-US-Sub2 group {gname!r}: use={use!r}")
        if gname in NON_US_SUB1_USE_GROUPS:
            if use != ["Sub"]:
                raise AssertionError(f"{label}: {gname} must use ['Sub'] only, got {use!r}")
            if g.get("type") == "url-test":
                assert_auto_probe_fields(g, label, expect_tolerance=True)
            elif g.get("type") == "fallback":
                assert_auto_probe_fields(g, label, expect_tolerance=False)

    # 4. Consumer boundary check (exact 12 business direct consumers, 0 indirect, 0 rules referencing US or child groups directly)
    business_groups = [g for g in groups if g["name"] != GLOBAL_GROUP]
    direct = [g["name"] for g in business_groups if US_GROUP in (g.get("proxies") or [])]
    if direct != EXPECTED_US_DIRECT_CONSUMERS:
        raise AssertionError(f"{label}: {US_GROUP} direct consumers changed: {direct}")
    indirect = [
        g["name"]
        for g in business_groups
        if g["name"] not in direct and any(p in direct for p in (g.get("proxies") or []))
    ]
    if indirect:
        raise AssertionError(f"{label}: unexpected indirect {US_GROUP} consumers: {indirect}")
    child_consumers = {
        child: [g["name"] for g in groups if child in (g.get("proxies") or [])]
        for child in (US_SUB1_CHILD, US_SUB2_CHILD)
        if child in by_name
    }
    for child, consumers in child_consumers.items():
        if consumers != [US_GROUP]:
            raise AssertionError(f"{label}: {child} must only be referenced by {US_GROUP}, got {consumers}")
    rules = data.get("rules") or []
    us_rules = [
        r for r in rules if isinstance(r, str) and any(n in r for n in (US_GROUP, US_SUB1_CHILD, US_SUB2_CHILD))
    ]
    if us_rules:
        raise AssertionError(f"{label}: unexpected rule directly referencing US group: {us_rules}")

    # 5. AI group options and AI rule order remain intact
    ai = by_name[AI_GROUP]
    if ai.get("type") != "select" or ai.get("proxies") != EXPECTED_AI_PROXIES:
        raise AssertionError(f"{label}: {AI_GROUP} options/order must stay unchanged: {ai}")
    if "use" in ai:
        raise AssertionError(f"{label}: {AI_GROUP} must not add 'use'")

    expected_ai_rules = [
        "RULE-SET,OpenAI,🤖 人工智能,no-resolve",
        "RULE-SET,Anthropic,🤖 人工智能,no-resolve",
        "RULE-SET,GitHubCopilot,🤖 人工智能,no-resolve",
        "RULE-SET,Gemini,🤖 人工智能,no-resolve",
        "RULE-SET,AIExtra,🤖 人工智能,no-resolve",
    ]
    actual_ai_rules = [r for r in rules if isinstance(r, str) and AI_GROUP in r]
    if actual_ai_rules != expected_ai_rules:
        raise AssertionError(f"{label}: AI rules changed: {actual_ai_rules}")

    adguard_idx = rules.index("RULE-SET,AdGuard,🛡️ 安全防护,no-resolve")
    anthropic_idx = rules.index("RULE-SET,Anthropic,🤖 人工智能,no-resolve")
    if anthropic_idx < adguard_idx:
        raise AssertionError(f"{label}: Anthropic rule must not be moved ahead of AdGuard")


def assert_high_multiplier_regex() -> None:
    if "," in EXPECTED_HIGH_MULTIPLIER_RE:
        raise AssertionError("high-multiplier regex must not contain bare commas (breaks QX policy parsing)")
    pattern = re.compile(EXPECTED_HIGH_MULTIPLIER_RE)
    for sample in HIGH_MULTIPLIER_POSITIVES:
        if not pattern.search(sample):
            raise AssertionError(f"high-multiplier regex failed to match {sample!r}")
    for sample in HIGH_MULTIPLIER_NEGATIVES:
        if pattern.search(sample):
            raise AssertionError(f"high-multiplier regex falsely matched {sample!r}")


def assert_mutation_rejected(data: dict, is_dual: bool, name: str, mutate) -> None:
    mutated = copy.deepcopy(data)
    mutate(mutated)
    try:
        assert_us_failclosed_contract(mutated, is_dual, f"mutation:{name}")
    except AssertionError:
        return
    raise AssertionError(f"negative mutation {name!r} was not caught")


def main() -> int:
    assert_high_multiplier_regex()

    for rel_path, is_dual in MIHOMO_CONFIGS:
        data = yaml.safe_load((ROOT / rel_path).read_text(encoding="utf-8"))
        assert_us_failclosed_contract(data, is_dual, rel_path)

    # Negative mutation tests against the source config
    source = yaml.safe_load((ROOT / "mihomo/verge/config.yaml").read_text(encoding="utf-8"))

    def remove_sub1_reject(cfg: dict) -> None:
        next(g for g in cfg["proxy-groups"] if g["name"] == US_SUB1_CHILD).pop("proxies")

    def remove_sub2_reject(cfg: dict) -> None:
        next(g for g in cfg["proxy-groups"] if g["name"] == US_SUB2_CHILD).pop("proxies")

    def add_direct_to_sub1(cfg: dict) -> None:
        next(g for g in cfg["proxy-groups"] if g["name"] == US_SUB1_CHILD)["proxies"] = ["REJECT", "DIRECT"]

    def flip_us_priority(cfg: dict) -> None:
        next(g for g in cfg["proxy-groups"] if g["name"] == US_GROUP)["proxies"] = [US_SUB2_CHILD, US_SUB1_CHILD]

    def leak_sub2_to_hk(cfg: dict) -> None:
        next(g for g in cfg["proxy-groups"] if g["name"] == "🇭🇰 香港节点")["use"] = ["Sub", "Sub2"]

    def drop_sub2_multiplier_exclude(cfg: dict) -> None:
        next(g for g in cfg["proxy-groups"] if g["name"] == US_SUB2_CHILD).pop("exclude-filter")

    def narrow_ai_group(cfg: dict) -> None:
        next(g for g in cfg["proxy-groups"] if g["name"] == AI_GROUP)["proxies"] = [US_GROUP]

    def move_anthropic_front(cfg: dict) -> None:
        r = cfg["rules"]
        r.remove("RULE-SET,Anthropic,🤖 人工智能,no-resolve")
        r.insert(0, "RULE-SET,Anthropic,🤖 人工智能,no-resolve")

    def add_include_all_providers_to_hk(cfg: dict) -> None:
        next(g for g in cfg["proxy-groups"] if g["name"] == "🇭🇰 香港节点")["include-all-providers"] = True

    def leak_sub2_child_into_global(cfg: dict) -> None:
        next(g for g in cfg["proxy-groups"] if g["name"] == GLOBAL_GROUP)["proxies"].append(US_SUB2_CHILD)

    def drop_sub2_timeout(cfg: dict) -> None:
        cfg["proxy-providers"]["Sub2"]["health-check"] = {"enable": False}

    mutations = (
        ("remove-sub1-reject", remove_sub1_reject),
        ("remove-sub2-reject", remove_sub2_reject),
        ("add-direct-to-sub1", add_direct_to_sub1),
        ("flip-us-priority", flip_us_priority),
        ("leak-sub2-to-hk", leak_sub2_to_hk),
        ("drop-sub2-multiplier-exclude", drop_sub2_multiplier_exclude),
        ("narrow-ai-group", narrow_ai_group),
        ("move-anthropic-front", move_anthropic_front),
        ("include-all-providers-hk", add_include_all_providers_to_hk),
        ("leak-sub2-child-global", leak_sub2_child_into_global),
        ("drop-sub2-timeout", drop_sub2_timeout),
    )
    for mut_name, fn in mutations:
        assert_mutation_rejected(source, True, mut_name, fn)

    # build_router_config.keep_proxy_providers must raise ValueError (not TypeError) on malformed non-string items.
    for bad_field, bad_val in (("use", [{"malformed": "Sub2"}]), ("proxies", [{"malformed": "US"}])):
        malformed = {
            "proxy-providers": {"Sub": {"type": "http"}, "Sub2": {"type": "http"}},
            "proxy-groups": [{"name": "G", "type": "select", bad_field: bad_val}],
        }
        try:
            build_router_config.keep_proxy_providers(malformed, {"Sub"})
        except ValueError:
            pass
        else:
            raise AssertionError(f"keep_proxy_providers did not reject malformed {bad_field!r} with ValueError")

    print(
        "US group fail-closed & Sub2 isolation contract passed: 4 Mihomo configs, 12 direct consumers, "
        f"explicit GLOBAL, {len(HIGH_MULTIPLIER_POSITIVES)}+{len(HIGH_MULTIPLIER_NEGATIVES)} multiplier regex samples "
        f"and {len(mutations)} negative mutations."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
