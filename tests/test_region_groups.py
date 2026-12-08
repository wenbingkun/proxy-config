#!/usr/bin/env python3
from __future__ import annotations

import re
from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parent.parent
CLASH_CONFIG = ROOT / "mihomo" / "verge" / "config.yaml"
QX_CONFIG = ROOT / "quantumultx" / "bootstrap.example.conf"

REGION_GROUPS = (
    "🇭🇰 香港节点",
    "🇨🇳 台湾节点",
    "🇯🇵 日本节点",
    "🇰🇷 韩国节点",
    "🇸🇬 狮城节点",
    "🇺🇸 美国节点",
    "🌏 东南亚节点",
    "🌏 亚洲其他节点",
    "🇪🇺 欧洲节点",
    "🌎 美洲节点",
    "🏝️ 大洋洲节点",
    "🌍 非洲节点",
)

REMOVED_GROUPS = (
    "🔄 备用线路",
    "🇲🇴 澳门节点",
    "🇬🇧 英国节点",
    "🇨🇦 加拿大节点",
    "🇦🇺 澳洲节点",
    "🇳🇿 新西兰节点",
    "🕌 中东节点",
    "🌏 中亚节点",
    "🕌 中东中亚节点",
    "🌎 北美节点",
    "🌎 南美节点",
    "🇦🇶 南极节点",
)

EXPECTED_SAMPLES = {
    "HK Hong Kong": "🇭🇰 香港节点",
    "TW Taiwan": "🇨🇳 台湾节点",
    "JP Tokyo": "🇯🇵 日本节点",
    "KR Seoul": "🇰🇷 韩国节点",
    "SG Singapore": "🇸🇬 狮城节点",
    "US Los Angeles": "🇺🇸 美国节点",
    "US CA Los Angeles": "🇺🇸 美国节点",
    "Malaysia Kuala Lumpur": "🌏 东南亚节点",
    "India Mumbai": "🌏 亚洲其他节点",
    "Mongolia Ulaanbaatar": "🌏 亚洲其他节点",
    "Kazakhstan Almaty": "🌏 亚洲其他节点",
    "Turkey Istanbul": "🌏 亚洲其他节点",
    "UK London": "🇪🇺 欧洲节点",
    "Canada Toronto": "🌎 美洲节点",
    "Mexico City": "🌎 美洲节点",
    "Puerto Rico": "🌎 美洲节点",
    "Brazil Sao Paulo": "🌎 美洲节点",
    "Australia Sydney": "🏝️ 大洋洲节点",
    "Fiji Suva": "🏝️ 大洋洲节点",
    "Papua New Guinea PG": "🏝️ 大洋洲节点",
    "巴布亚新几内亚丨3x PG": "🏝️ 大洋洲节点",
    "Guinea Conakry GN": "🌍 非洲节点",
    "South Africa Johannesburg": "🌍 非洲节点",
}

NO_REGION_SAMPLES = (
    "Made in premium line",
    "My backup server",
    "Premium at edge",
    "Antarctica Research",
)


US_GROUP = "🇺🇸 美国节点"
US_SUB1_CHILD = "🇺🇸 美国 · Sub1自动"
US_SUB2_CHILD = "🇺🇸 美国 · Sub2兜底"


def load_clash_filters() -> dict[str, str]:
    data = yaml.safe_load(CLASH_CONFIG.read_text(encoding="utf-8")) or {}
    groups = data.get("proxy-groups", [])
    by_name = {group["name"]: group for group in groups if isinstance(group, dict) and "name" in group}
    filters = {
        name: by_name[name]["filter"]
        for name in REGION_GROUPS
        if name != US_GROUP and name in by_name and isinstance(by_name[name].get("filter"), str)
    }
    if US_SUB1_CHILD in by_name and isinstance(by_name[US_SUB1_CHILD].get("filter"), str):
        filters[US_GROUP] = by_name[US_SUB1_CHILD]["filter"]
    if (
        US_SUB2_CHILD not in by_name
        or by_name[US_SUB2_CHILD].get("filter") != filters.get(US_GROUP)
    ):
        raise AssertionError(f"Clash {US_SUB2_CHILD} filter must match {US_SUB1_CHILD}")
    missing = sorted(set(REGION_GROUPS) - set(filters))
    if missing:
        raise AssertionError(f"Clash missing region filters: {missing}")

    group_types = {
        name: by_name[name].get("type")
        for name in REGION_GROUPS
        if name in by_name
    }
    expected_types = {
        name: "fallback" if name == US_GROUP else "url-test"
        for name in REGION_GROUPS
    }
    if group_types != expected_types:
        raise AssertionError(
            f"Clash region group types mismatch: expected {expected_types}, got {group_types}"
        )
    return filters


QX_BENCHMARK_SUFFIX = ", check-interval=180, tolerance=80"
QX_SUB1_PREFIX = ", resource-tag-regex=^Sub$"


def load_qx_filters() -> dict[str, str]:
    filters: dict[str, str] = {}
    group_types: dict[str, str] = {}
    for line in QX_CONFIG.read_text(encoding="utf-8").splitlines():
        group_type, separator, rest = line.partition("=")
        if not separator:
            continue
        if ", server-tag-regex=" not in rest:
            name, _, members_rest = rest.partition(", ")
            if name == US_GROUP:
                if not members_rest.startswith(f"{US_SUB1_CHILD}, {US_SUB2_CHILD}, img-url="):
                    raise AssertionError(
                        f"QX {US_GROUP} must reference {US_SUB1_CHILD} then {US_SUB2_CHILD}"
                    )
                group_types[US_GROUP] = group_type
            continue
        name_and_res, rest = rest.split(", server-tag-regex=", 1)
        if name_and_res.endswith(QX_SUB1_PREFIX):
            name = name_and_res.removesuffix(QX_SUB1_PREFIX)
        else:
            name = name_and_res
        if name not in REGION_GROUPS and name != US_SUB1_CHILD:
            continue
        regex, separator, _ = rest.rpartition(", img-url=")
        if not separator:
            raise AssertionError(f"QX region group {name!r} has no img-url")
        if group_type == "url-latency-benchmark":
            if not regex.endswith(QX_BENCHMARK_SUFFIX):
                raise AssertionError(
                    f"QX region group {name!r} must end with {QX_BENCHMARK_SUFFIX!r}"
                )
            regex = regex.removesuffix(QX_BENCHMARK_SUFFIX)
        if name == US_SUB1_CHILD:
            if not name_and_res.endswith(QX_SUB1_PREFIX):
                raise AssertionError(f"QX {US_SUB1_CHILD} must bind Sub via {QX_SUB1_PREFIX!r}")
            filters[US_GROUP] = regex
        else:
            if not name_and_res.endswith(QX_SUB1_PREFIX):
                raise AssertionError(f"QX region group {name!r} must bind Sub via {QX_SUB1_PREFIX!r}")
            group_types[name] = group_type
            filters[name] = regex
    missing = sorted(set(REGION_GROUPS) - set(filters))
    if missing:
        raise AssertionError(f"QX missing region filters: {missing}")

    expected_types = {
        name: "static" if name == US_GROUP else "url-latency-benchmark"
        for name in REGION_GROUPS
    }
    if group_types != expected_types:
        raise AssertionError(
            f"QX region group types mismatch: expected {expected_types}, got {group_types}"
        )
    return filters


def matching_groups(name: str, patterns: dict[str, re.Pattern[str]]) -> list[str]:
    return [group for group, pattern in patterns.items() if pattern.search(name)]


def main() -> int:
    clash_filters = load_clash_filters()
    qx_filters = load_qx_filters()
    if clash_filters != qx_filters:
        mismatched = sorted(
            name for name in REGION_GROUPS if clash_filters[name] != qx_filters[name]
        )
        raise AssertionError(f"Clash/QX region regex mismatch: {mismatched}")

    patterns = {name: re.compile(regex) for name, regex in clash_filters.items()}
    for sample, expected in EXPECTED_SAMPLES.items():
        matched = matching_groups(sample, patterns)
        if matched != [expected]:
            raise AssertionError(f"{sample!r}: expected {[expected]}, got {matched}")

    for sample in NO_REGION_SAMPLES:
        matched = matching_groups(sample, patterns)
        if matched:
            raise AssertionError(f"{sample!r}: expected no region, got {matched}")

    current_text = "\n".join(
        path.read_text(encoding="utf-8")
        for path in (
            CLASH_CONFIG,
            ROOT / "mihomo" / "verge" / "config-single.yaml",
            ROOT / "mihomo" / "shellcrash" / "config-router.template.yaml",
            ROOT / "mihomo" / "shellcrash" / "config-router-single.template.yaml",
            QX_CONFIG,
            ROOT / "quantumultx" / "filter" / "repo.snippet",
            ROOT / "rules" / "local_rules.yaml",
        )
    )
    residual = [name for name in REMOVED_GROUPS if name in current_text]
    if residual:
        raise AssertionError(f"removed region groups still referenced: {residual}")

    print(
        f"Region group tests passed: {len(REGION_GROUPS)} groups, "
        f"{len(EXPECTED_SAMPLES)} positive and {len(NO_REGION_SAMPLES)} negative samples."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
