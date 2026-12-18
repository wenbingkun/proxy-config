#!/usr/bin/env python3
"""Offline regression contracts for single-subscription Mihomo configs,
US select fail-closed (REJECT), health-check tuning, explicit GLOBAL, and AI group/rule guards.
"""
from __future__ import annotations

import copy
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]

MIHOMO_CONFIGS = (
    "mihomo/verge/config.yaml",
    "mihomo/shellcrash/config-router.template.yaml",
)

US_GROUP = "🇺🇸 美国节点"
FORBIDDEN_US_CHILDREN = ("🇺🇸 美国 · Sub1自动", "🇺🇸 美国 · Sub2兜底")
GLOBAL_GROUP = "GLOBAL"
AI_GROUP = "🤖 人工智能"
EXPECTED_TEST_URL = "https://www.gstatic.com/generate_204"
EXPECTED_US_FILTER = r"(?i)美国|美國|(^|[^a-z])(us|usa|united ?states)([^a-z]|$)"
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
    "📡 网络测速",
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
EXPECTED_SUB_USE_GROUP_TYPES = {
    "🚀 手动切换": "select",
    "♻️ 自动选择": "url-test",
    "🌐 故障转移": "fallback",
    "🇭🇰 香港节点": "url-test",
    "🇨🇳 台湾节点": "url-test",
    "🇯🇵 日本节点": "url-test",
    "🇰🇷 韩国节点": "url-test",
    "🇺🇸 美国节点": "select",
    "🇸🇬 狮城节点": "url-test",
    "🌏 东南亚节点": "url-test",
    "🌏 亚洲其他节点": "url-test",
    "🇪🇺 欧洲节点": "url-test",
    "🌎 美洲节点": "url-test",
    "🏝️ 大洋洲节点": "url-test",
    "🌍 非洲节点": "url-test",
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


def assert_us_failclosed_contract(data: dict, label: str) -> None:
    providers = data.get("proxy-providers")
    if not isinstance(providers, dict):
        raise AssertionError(f"{label}: missing proxy-providers mapping")

    if set(providers) != {"Sub"}:
        raise AssertionError(f"{label}: single-subscription config must define only 'Sub', got {sorted(providers)}")

    sub1 = providers.get("Sub")
    if not isinstance(sub1, dict):
        raise AssertionError(f"{label}: missing Sub provider")
    expected_provider_hc = {"enable": False, "timeout": 3000}
    if sub1.get("health-check") != expected_provider_hc:
        raise AssertionError(
            f"{label}: Sub health-check must delegate scheduling to lazy 180s groups while pinning timeout=3000: "
            f"{sub1.get('health-check')!r} != {expected_provider_hc!r}"
        )

    groups = data.get("proxy-groups")
    if not isinstance(groups, list):
        raise AssertionError(f"{label}: missing proxy-groups list")

    expected_order = EXPECTED_BASE_GROUP_ORDER + [GLOBAL_GROUP]
    names = [g.get("name") for g in groups if isinstance(g, dict)]
    if names != expected_order:
        raise AssertionError(f"{label}: proxy-group names/order changed: {names}")

    by_name = {g["name"]: g for g in groups}

    # Explicit GLOBAL group must keep DIRECT first (matching Mihomo's default) and never pull providers directly.
    global_group = by_name[GLOBAL_GROUP]
    expected_global_proxies = ["DIRECT"] + EXPECTED_BASE_GROUP_ORDER + ["REJECT"]
    if global_group.get("type") != "select" or global_group.get("proxies") != expected_global_proxies:
        raise AssertionError(f"{label}: explicit {GLOBAL_GROUP} group mismatch: {global_group!r}")
    if "use" in global_group:
        raise AssertionError(f"{label}: {GLOBAL_GROUP} must not reference providers via 'use'")

    # 1. Single-subscription US select group contract with static REJECT fail-closed.
    for forbidden_child in FORBIDDEN_US_CHILDREN:
        if forbidden_child in by_name:
            raise AssertionError(f"{label}: forbidden legacy US child group {forbidden_child!r} found")
    us = by_name[US_GROUP]
    if us.get("type") != "select":
        raise AssertionError(f"{label}: {US_GROUP} type must be 'select', got {us.get('type')!r}")
    if us.get("proxies") != ["REJECT"]:
        raise AssertionError(
            f"{label}: {US_GROUP} must set static proxies=['REJECT'] only, got {us.get('proxies')!r}"
        )
    if us.get("use") != ["Sub"]:
        raise AssertionError(f"{label}: {US_GROUP} must use ['Sub'] only, got {us.get('use')!r}")
    if us.get("filter") != EXPECTED_US_FILTER:
        raise AssertionError(f"{label}: {US_GROUP} filter regex changed")
    for probe_key in ("url", "expected-status", "interval", "timeout", "tolerance", "max-failed-times", "lazy"):
        if probe_key in us:
            raise AssertionError(f"{label}: select group {US_GROUP} must not set probe key {probe_key!r}")

    # 2. Single-provider & probe tuning checks across all groups
    for g in groups:
        gname = g["name"]
        for implicit_key in ("include-all", "include-all-proxies", "include-all-providers"):
            if g.get(implicit_key):
                raise AssertionError(f"{label}: {gname!r} must not set {implicit_key}")
        use = g.get("use") or []
        if gname in EXPECTED_SUB_USE_GROUP_TYPES:
            if use != ["Sub"]:
                raise AssertionError(f"{label}: {gname} must use ['Sub'] only, got {use!r}")
            expected_type = EXPECTED_SUB_USE_GROUP_TYPES[gname]
            if g.get("type") != expected_type:
                raise AssertionError(
                    f"{label}: {gname} expected type={expected_type!r}, got {g.get('type')!r}"
                )
            if expected_type == "url-test":
                assert_auto_probe_fields(g, label, expect_tolerance=True)
            elif expected_type == "fallback":
                assert_auto_probe_fields(g, label, expect_tolerance=False)
        elif use:
            raise AssertionError(f"{label}: non-provider group {gname!r} must not set use={use!r}")

    # 3. Consumer boundary check (exact 13 business direct consumers, 0 indirect, 0 rules referencing US directly)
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
    rules = data.get("rules") or []
    us_rules = [
        r for r in rules if isinstance(r, str) and any(n in r for n in (US_GROUP, *FORBIDDEN_US_CHILDREN))
    ]
    if us_rules:
        raise AssertionError(f"{label}: unexpected rule directly referencing US group: {us_rules}")

    # 4. AI group options and AI rule order remain intact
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


def assert_mutation_rejected(data: dict, name: str, mutate) -> None:
    mutated = copy.deepcopy(data)
    mutate(mutated)
    try:
        assert_us_failclosed_contract(mutated, f"mutation:{name}")
    except AssertionError:
        return
    raise AssertionError(f"negative mutation {name!r} was not caught")


def main() -> int:
    for rel_path in MIHOMO_CONFIGS:
        raw = (ROOT / rel_path).read_text(encoding="utf-8")
        if "Sub2" in raw:
            raise AssertionError(f"{rel_path}: unexpected Sub2 reference in single-subscription config")
        data = yaml.safe_load(raw)
        assert_us_failclosed_contract(data, rel_path)

    # Negative mutation tests against the source config
    source = yaml.safe_load((ROOT / "mihomo/verge/config.yaml").read_text(encoding="utf-8"))

    def remove_us_reject(cfg: dict) -> None:
        next(g for g in cfg["proxy-groups"] if g["name"] == US_GROUP).pop("proxies")

    def add_direct_to_us(cfg: dict) -> None:
        next(g for g in cfg["proxy-groups"] if g["name"] == US_GROUP)["proxies"] = ["REJECT", "DIRECT"]

    def convert_us_to_fallback(cfg: dict) -> None:
        next(g for g in cfg["proxy-groups"] if g["name"] == US_GROUP)["type"] = "fallback"

    def convert_us_to_url_test(cfg: dict) -> None:
        next(g for g in cfg["proxy-groups"] if g["name"] == US_GROUP)["type"] = "url-test"

    def add_sub2_provider(cfg: dict) -> None:
        cfg["proxy-providers"]["Sub2"] = copy.deepcopy(cfg["proxy-providers"]["Sub"])

    def narrow_ai_group(cfg: dict) -> None:
        next(g for g in cfg["proxy-groups"] if g["name"] == AI_GROUP)["proxies"] = [US_GROUP]

    def move_anthropic_front(cfg: dict) -> None:
        r = cfg["rules"]
        r.remove("RULE-SET,Anthropic,🤖 人工智能,no-resolve")
        r.insert(0, "RULE-SET,Anthropic,🤖 人工智能,no-resolve")

    def add_include_all_providers_to_hk(cfg: dict) -> None:
        next(g for g in cfg["proxy-groups"] if g["name"] == "🇭🇰 香港节点")["include-all-providers"] = True

    def add_use_to_global(cfg: dict) -> None:
        next(g for g in cfg["proxy-groups"] if g["name"] == GLOBAL_GROUP)["use"] = ["Sub"]

    def drop_sub_timeout(cfg: dict) -> None:
        cfg["proxy-providers"]["Sub"]["health-check"] = {"enable": False}

    def downgrade_auto_to_select(cfg: dict) -> None:
        g = next(g for g in cfg["proxy-groups"] if g["name"] == "♻️ 自动选择")
        g["type"] = "select"
        for key in ("url", "expected-status", "interval", "timeout", "tolerance", "max-failed-times", "lazy"):
            g.pop(key, None)

    def downgrade_fallback_to_select(cfg: dict) -> None:
        g = next(g for g in cfg["proxy-groups"] if g["name"] == "🌐 故障转移")
        g["type"] = "select"
        for key in ("url", "expected-status", "interval", "timeout", "max-failed-times", "lazy"):
            g.pop(key, None)

    mutations = (
        ("remove-us-reject", remove_us_reject),
        ("add-direct-to-us", add_direct_to_us),
        ("convert-us-to-fallback", convert_us_to_fallback),
        ("convert-us-to-url-test", convert_us_to_url_test),
        ("add-sub2-provider", add_sub2_provider),
        ("narrow-ai-group", narrow_ai_group),
        ("move-anthropic-front", move_anthropic_front),
        ("include-all-providers-hk", add_include_all_providers_to_hk),
        ("add-use-global", add_use_to_global),
        ("drop-sub-timeout", drop_sub_timeout),
        ("downgrade-auto-to-select", downgrade_auto_to_select),
        ("downgrade-fallback-to-select", downgrade_fallback_to_select),
    )
    for mut_name, fn in mutations:
        assert_mutation_rejected(source, mut_name, fn)

    print(
        f"US group fail-closed & single-subscription contract passed: {len(MIHOMO_CONFIGS)} Mihomo configs, "
        f"{len(EXPECTED_US_DIRECT_CONSUMERS)} direct consumers, explicit GLOBAL and {len(mutations)} negative mutations."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
