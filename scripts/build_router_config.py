#!/usr/bin/env python3
from __future__ import annotations

import argparse
import copy
import re
import sys
from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parent.parent
SOURCE_PATH = ROOT / "mihomo" / "verge" / "config.yaml"
WINDOWS_SINGLE_OUTPUT_PATH = ROOT / "mihomo" / "verge" / "config-single.yaml"
ROUTER_DUAL_OUTPUT_PATH = ROOT / "mihomo" / "shellcrash" / "config-router.template.yaml"
ROUTER_SINGLE_OUTPUT_PATH = ROOT / "mihomo" / "shellcrash" / "config-router-single.template.yaml"

# ShellCrash keeps these sections when its default configuration override is enabled.
POLICY_SECTIONS = (
    "proxies",
    "proxy-providers",
    "proxy-groups",
    "rule-providers",
    "sub-rules",
    "rules",
    "listeners",
)

# These valid example URLs keep the public template acceptable to `mihomo -t`.
# The router deployment script replaces the full values with device-local secrets.
PROVIDER_PLACEHOLDERS = {
    "Sub": "https://example.com/__SUB_URL_1__",
    "Sub2": "https://example.com/__SUB_URL_2__",
}


class QuotedString(str):
    """String that must remain quoted in generated YAML."""


class NoAliasDumper(yaml.SafeDumper):
    def ignore_aliases(self, data: object) -> bool:
        return True


def represent_quoted_string(dumper: yaml.SafeDumper, value: QuotedString):
    return dumper.represent_scalar("tag:yaml.org,2002:str", value, style='"')


NoAliasDumper.add_representer(QuotedString, represent_quoted_string)


def load_source() -> dict[str, object]:
    data = yaml.safe_load(SOURCE_PATH.read_text(encoding="utf-8")) or {}
    if not isinstance(data, dict):
        raise ValueError(f"{SOURCE_PATH} must contain a mapping at top level")
    return data


def validate_references(
    config: dict[str, object], required_proxy_providers: set[str]
) -> None:
    proxies = config.get("proxies", [])
    providers = config.get("proxy-providers")
    groups = config.get("proxy-groups")
    rule_providers = config.get("rule-providers")
    rules = config.get("rules")

    if not isinstance(providers, dict) or not providers:
        raise ValueError("router template requires a non-empty 'proxy-providers' mapping")
    if not isinstance(groups, list) or not groups:
        raise ValueError("router template requires a non-empty 'proxy-groups' list")
    if not isinstance(rule_providers, dict) or not rule_providers:
        raise ValueError("router template requires a non-empty 'rule-providers' mapping")
    if not isinstance(rules, list) or not rules:
        raise ValueError("router template requires a non-empty 'rules' list")

    missing_placeholders = sorted(required_proxy_providers - set(providers))
    if missing_placeholders:
        raise ValueError(
            "missing proxy providers required for local injection: "
            + ", ".join(missing_placeholders)
        )

    group_names: set[str] = set()
    for group in groups:
        if not isinstance(group, dict) or not isinstance(group.get("name"), str):
            raise ValueError("every proxy group must be a mapping with a string 'name'")
        name = group["name"]
        if name in group_names:
            raise ValueError(f"duplicate proxy group name: {name}")
        group_names.add(name)

    if not isinstance(proxies, list):
        raise ValueError("router template field 'proxies' must be a list when present")
    proxy_names: set[str] = set()
    for proxy in proxies:
        if not isinstance(proxy, dict) or not isinstance(proxy.get("name"), str):
            raise ValueError("every static proxy must be a mapping with a string 'name'")
        proxy_names.add(proxy["name"])

    provider_names = set(providers)
    builtin_targets = {"DIRECT", "REJECT", "REJECT-DROP", "PASS", "COMPATIBLE"}
    known_targets = group_names | proxy_names | builtin_targets
    for group in groups:
        name = str(group["name"])
        use = group.get("use", [])
        if not isinstance(use, list) or not all(isinstance(item, str) for item in use):
            raise ValueError(f"proxy group {name!r} field 'use' must be a list of strings")
        missing = sorted(set(use) - provider_names)
        if missing:
            raise ValueError(
                f"proxy group {name!r} references missing proxy providers: {', '.join(missing)}"
            )
        targets = group.get("proxies", [])
        if not isinstance(targets, list) or not all(isinstance(item, str) for item in targets):
            raise ValueError(f"proxy group {name!r} field 'proxies' must be a list of strings")
        missing_targets = sorted(set(targets) - known_targets)
        if missing_targets:
            raise ValueError(
                f"proxy group {name!r} references missing proxies or groups: "
                + ", ".join(missing_targets)
            )
        if not use and not targets:
            raise ValueError(f"proxy group {name!r} has neither 'use' nor 'proxies'")

    rule_provider_names = set(rule_providers)
    known_policies = group_names | builtin_targets
    for index, rule in enumerate(rules, start=1):
        if not isinstance(rule, str):
            raise ValueError(f"rule {index} must be a string")
        fields = [field.strip() for field in rule.split(",")]
        if fields[0] == "RULE-SET":
            if len(fields) < 3:
                raise ValueError(f"rule {index} is an incomplete RULE-SET rule: {rule}")
            if fields[1] not in rule_provider_names:
                raise ValueError(
                    f"rule {index} references missing rule provider {fields[1]!r}"
                )
            policy = fields[2]
        elif fields[0] == "MATCH":
            if len(fields) < 2:
                raise ValueError(f"rule {index} is an incomplete MATCH rule: {rule}")
            policy = fields[1]
        elif len(fields) >= 3:
            policy = fields[2]
        else:
            continue
        if policy not in known_policies:
            raise ValueError(f"rule {index} references missing policy {policy!r}")


def keep_proxy_providers(config: dict[str, object], provider_names: set[str]) -> None:
    providers = config.get("proxy-providers")
    if not isinstance(providers, dict):
        raise ValueError("source config must contain a 'proxy-providers' mapping")

    for name in list(providers):
        if name not in provider_names:
            providers.pop(name)

    groups = config.get("proxy-groups")
    if isinstance(groups, list):
        dropped_groups: set[str] = set()
        kept_groups: list[object] = []
        for group in groups:
            if isinstance(group, dict):
                group_name = group.get("name")
                if "use" in group:
                    original_use = group["use"]
                    if not isinstance(original_use, list) or not all(
                        isinstance(item, str) for item in original_use
                    ):
                        raise ValueError(
                            f"proxy group {group_name!r} field 'use' must be a list of strings"
                        )
                    filtered_use = [name for name in original_use if name in provider_names]
                    if original_use and not filtered_use:
                        if group.get("hidden") is True and isinstance(group_name, str):
                            dropped_groups.add(group_name)
                            continue
                        raise ValueError(
                            f"proxy group {group_name!r} lost all providers after filtering"
                        )
                    group["use"] = filtered_use
                if "proxies" in group:
                    original_proxies = group["proxies"]
                    if not isinstance(original_proxies, list) or not all(
                        isinstance(item, str) for item in original_proxies
                    ):
                        raise ValueError(
                            f"proxy group {group_name!r} field 'proxies' must be a list of strings"
                        )
            kept_groups.append(group)

        while dropped_groups:
            newly_dropped: set[str] = set()
            next_groups: list[object] = []
            for group in kept_groups:
                if isinstance(group, dict) and "proxies" in group:
                    original_proxies = group["proxies"]
                    filtered_proxies = [
                        target for target in original_proxies if target not in dropped_groups
                    ]
                    if original_proxies and not filtered_proxies and not group.get("use"):
                        if group.get("hidden") is True and isinstance(group.get("name"), str):
                            newly_dropped.add(group["name"])
                            continue
                        raise ValueError(
                            f"proxy group {group.get('name')!r} has no remaining targets after pruning"
                        )
                    group["proxies"] = filtered_proxies
                next_groups.append(group)
            kept_groups = next_groups
            dropped_groups = newly_dropped

        config["proxy-groups"] = kept_groups

    def prune_uses(value: object) -> None:
        if isinstance(value, dict):
            use = value.get("use")
            if isinstance(use, list):
                if not all(isinstance(item, str) for item in use):
                    raise ValueError("field 'use' must be a list of strings")
                value["use"] = [name for name in use if name in provider_names]
            for child in value.values():
                prune_uses(child)
        elif isinstance(value, list):
            for child in value:
                prune_uses(child)

    prune_uses(config)


def dump_config(config: dict[str, object]) -> str:
    rendered = yaml.dump(
        config,
        Dumper=NoAliasDumper,
        allow_unicode=True,
        default_flow_style=False,
        sort_keys=False,
        width=120,
    )
    if re.search(r"(?m)^\s*(?:<<:|[*&][A-Za-z0-9_-]+)", rendered):
        raise ValueError("generated config still contains YAML anchors or aliases")
    return rendered


def build_windows_single_config() -> str:
    output = load_source()
    provider_names = {"Sub"}
    keep_proxy_providers(output, provider_names)
    validate_references(output, provider_names)

    rendered = dump_config(output)
    if "Sub2" in rendered:
        raise ValueError("generated Windows single-subscription config still references Sub2")
    header = (
        "# Repository artifact generated by scripts/build_router_config.py. Do not edit it by hand.\n"
        "# Source of truth: mihomo/verge/config.yaml\n"
        "# Windows single-subscription variant: only proxy provider Sub is retained.\n\n"
    )
    return header + rendered


def build_router_config(subscription_count: int) -> str:
    if subscription_count not in (1, 2):
        raise ValueError("subscription_count must be 1 or 2")

    source = load_source()
    output: dict[str, object] = {}
    for section in POLICY_SECTIONS:
        if section in source:
            output[section] = copy.deepcopy(source[section])

    provider_names = {"Sub"} if subscription_count == 1 else {"Sub", "Sub2"}
    keep_proxy_providers(output, provider_names)

    providers = output.get("proxy-providers")
    if not isinstance(providers, dict):
        raise ValueError("source config must contain a 'proxy-providers' mapping")

    for name in provider_names:
        placeholder = PROVIDER_PLACEHOLDERS[name]
        provider = providers.get(name)
        if not isinstance(provider, dict):
            raise ValueError(f"proxy provider {name!r} must be a mapping")
        provider["url"] = QuotedString(placeholder)

    validate_references(output, provider_names)

    rendered = dump_config(output)

    header = (
        "# Generated by scripts/build_router_config.py. Do not edit by hand.\n"
        "# Source of truth: mihomo/verge/config.yaml\n"
        "# ShellCrash owns ports, DNS, TUN, sniffer, controller and other runtime settings.\n"
        "# Keep ShellCrash configuration override enabled when using this policy template.\n\n"
    )
    return header + rendered


def check_output(path: Path, expected: str) -> bool:
    actual = path.read_text(encoding="utf-8") if path.exists() else None
    if actual == expected:
        return True
    print(f"Generated file is out of date: {path.relative_to(ROOT)}", file=sys.stderr)
    return False


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Generate the Windows single-subscription config and ShellCrash policy templates."
    )
    parser.add_argument("--check", action="store_true", help="verify the generated file")
    args = parser.parse_args()

    try:
        outputs = {
            WINDOWS_SINGLE_OUTPUT_PATH: build_windows_single_config(),
            ROUTER_DUAL_OUTPUT_PATH: build_router_config(2),
            ROUTER_SINGLE_OUTPUT_PATH: build_router_config(1),
        }
    except (OSError, ValueError, yaml.YAMLError) as exc:
        print(f"Router config build failed: {exc}", file=sys.stderr)
        return 1

    if args.check:
        results = [check_output(path, rendered) for path, rendered in outputs.items()]
        return 0 if all(results) else 1

    for path, rendered in outputs.items():
        current = path.read_text(encoding="utf-8") if path.exists() else None
        if current == rendered:
            print(f"Generated file is already up to date: {path.relative_to(ROOT)}")
            continue
        path.write_text(rendered, encoding="utf-8")
        print(f"Updated generated file: {path.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
