#!/bin/sh

set -eu
umask 077

DEFAULT_TEMPLATE_URL='https://raw.githubusercontent.com/wenbingkun/proxy-config/main/mihomo/shellcrash/config-router.template.yaml'
PLACEHOLDER_1='https://example.com/__SUB_URL_1__'
PLACEHOLDER_2='https://example.com/__SUB_URL_2__'

deploy_tmp_dir=''
deploy_lock_dir=''
deploy_lock_owned=0
deploy_transaction_started=0
deploy_keep_recovery=0
deploy_lock_identity=''
deploy_stage_path=''
deploy_backup_stage_path=''
shellcrash_tmp_root=''
provider_cache_backup_dir=''
provider_cache_transaction_started=0
invalidate_sub_cache=0
invalidate_sub2_cache=0
verify_sub_provider=0
sub_cache_path=''
sub2_cache_path=''
shellcrash_error_yaml=''
template_sha256=''
deploy_nl='
'

log() {
    printf '%s\n' "$*"
}

fail() {
    printf '错误：%s\n' "$*" >&2
    exit 1
}

cleanup() {
    if [ -n "$deploy_stage_path" ] && [ -f "$deploy_stage_path" ]; then
        rm -f "$deploy_stage_path"
    fi
    if [ -n "$deploy_backup_stage_path" ] && [ -f "$deploy_backup_stage_path" ]; then
        rm -f "$deploy_backup_stage_path"
    fi
    if [ "$deploy_keep_recovery" = 0 ] && [ -n "$deploy_tmp_dir" ] && [ -d "$deploy_tmp_dir" ] && [ -n "$shellcrash_tmp_root" ]; then
        case "$deploy_tmp_dir" in
            "$shellcrash_tmp_root"/proxy-config.*) rm -rf "$deploy_tmp_dir" ;;
        esac
    fi
    if [ "$deploy_lock_owned" = 1 ] && [ "$(cat "$deploy_lock_dir/owner" 2>/dev/null)" = "$deploy_lock_identity" ]; then
        rm -f "$deploy_lock_dir/owner"
        rmdir "$deploy_lock_dir" 2>/dev/null || true
    fi
}

finish() {
    deploy_exit=$?
    trap - 0
    trap '' 1 2 15
    if [ "$deploy_transaction_started" = 1 ]; then
        set +e
        if ! recover_deployment; then
            deploy_exit=1
        fi
        [ "$deploy_exit" -ne 0 ] || deploy_exit=1
    fi
    set +e
    cleanup
    exit "$deploy_exit"
}

trap finish 0
trap 'exit 129' 1
trap 'exit 130' 2
trap 'exit 143' 15

process_identity() {
    # Linux /proc starttime distinguishes PID reuse; boot_id distinguishes reboots.
    [ -r "/proc/$1/stat" ] || return 1
    process_start=$(sed 's/.*) //' "/proc/$1/stat" | awk '{print $20}')
    [ -n "$process_start" ] || return 1
    printf '%s %s %s' "$1" "$deploy_boot_id" "$process_start"
}

acquire_deploy_lock() {
    deploy_boot_id=$(cat /proc/sys/kernel/random/boot_id) || fail '无法读取 boot_id，不能安全获取部署锁'
    deploy_lock_identity=$(process_identity "$$") || fail '无法读取部署进程身份'
    if ! mkdir "$deploy_lock_dir" 2>/dev/null; then
        old_owner=$(cat "$deploy_lock_dir/owner" 2>/dev/null) || fail '部署锁缺少所有者信息，请先核实旧任务；不会自动删除'
        read -r owner_pid owner_boot owner_start extra <<OWNER
$old_owner
OWNER
        case "$owner_pid:$owner_start" in
            *[!0-9:]*|:*|*:) fail '部署锁身份无效，请先核实旧任务' ;;
        esac
        [ -n "$owner_boot" ] && [ -z "$extra" ] || fail '部署锁身份无效'
        if [ "$owner_boot" = "$deploy_boot_id" ]; then
            current_owner=$(process_identity "$owner_pid") || current_owner=''
            [ "$current_owner" != "$old_owner" ] || fail '已有配置部署任务正在运行'
            # Permission failures must not be interpreted as proof of death.
            if [ -d "/proc/$owner_pid" ] && [ -z "$current_owner" ]; then
                fail '无法核实部署锁所有者，保留锁'
            fi
        fi
        # Only one reclaimer can rename this dead owner's directory. Contenders
        # cannot remove a newly acquired lock after it has been replaced.
        mkdir "$deploy_lock_dir/reclaim" 2>/dev/null || fail '旧部署锁正在回收或回收曾中断，请先核实'
        if [ "$(cat "$deploy_lock_dir/owner" 2>/dev/null)" != "$old_owner" ]; then
            rmdir "$deploy_lock_dir/reclaim" 2>/dev/null || true
            fail '部署锁身份已变化'
        fi
        stale_lock="$deploy_lock_dir.stale.$$"
        [ ! -e "$stale_lock" ] || fail '旧锁隔离路径已存在，请先核实'
        mv "$deploy_lock_dir" "$stale_lock" || fail '无法隔离旧部署锁'
        rm -f "$stale_lock/owner"
        rmdir "$stale_lock/reclaim" "$stale_lock" || fail '旧部署锁含未知文件，保留供核实'
        mkdir "$deploy_lock_dir" 2>/dev/null || fail '已有配置部署任务正在运行'
    fi
    deploy_lock_owned=1
    printf '%s\n' "$deploy_lock_identity" >"$deploy_lock_dir/owner"
}

validate_subscription_url() {
    subscription_name=$1
    subscription_value=$2

    case "$subscription_value" in
        http://*|https://*) ;;
        *) fail "$subscription_name 必须是 http:// 或 https:// URL" ;;
    esac
    case "$subscription_value" in
        *"$deploy_nl"*) fail "$subscription_name 不能包含空白字符" ;;
    esac
    if printf '%s' "$subscription_value" | LC_ALL=C grep -q '[[:space:]]'; then
        fail "$subscription_name 不能包含空白字符"
    fi
    case "$subscription_value" in
        *\\*|*\"*) fail "$subscription_name 不能包含反斜杠或双引号" ;;
    esac
}

escape_sed_replacement() {
    printf '%s' "$1" | sed 's/[\\&|]/\\&/g'
}

count_fixed_occurrences() {
    occurrence_value=$1
    occurrence_file=$2
    awk -v needle="$occurrence_value" '
        {
            remaining = $0
            while ((position = index(remaining, needle)) > 0) {
                count++
                remaining = substr(remaining, position + length(needle))
            }
        }
        END { print count + 0 }
    ' "$occurrence_file"
}

download_template() {
    download_url=$1
    download_path=$2

    # curl enforces a whole-transfer limit; wget -T only bounds idle reads.
    # stderr is discarded because a custom TEMPLATE_URL may carry credentials.
    curl -fsL --proto '=https' --proto-redir '=https' --connect-timeout 15 --max-time 120 -o "$download_path" "$download_url" 2>/dev/null
}

inspect_proxy_providers() {
    inspect_mode=$1
    inspect_file=$2
    # Strictly parse single-document YAML with standard block-mapping `proxy-providers:`.
    # Uses an explicit whitelist for top-level keys, provider names, and direct provider
    # fields so YAML multi-doc streams, indented root mappings, escaped/quoted keys,
    # flow mappings, explicit `?` keys, anchors/aliases/merge keys, or multiline `url:`
    # continuations all fail closed rather than disagreeing with YAML parsers.
    # Output lines: `<provider_name><TAB><direct_url_or_empty>` (one per provider).
    # Exit codes:
    #   0: parsed cleanly (may be empty if no `proxy-providers` section in existing mode)
    #   2: unsupported / ambiguous YAML syntax
    [ -f "$inspect_file" ] || return 0
    # Reject NUL bytes before awk runs (awk stops at NUL in C strings).
    if [ "$(LC_ALL=C tr -cd '\000' <"$inspect_file" | wc -c)" -ne 0 ]; then
        return 2
    fi
    # Reject trailing bare CR at EOF (a CR with no following LF).
    if [ "$(LC_ALL=C tail -c 1 "$inspect_file" | LC_ALL=C tr -cd '\r' | wc -c)" -ne 0 ]; then
        return 2
    fi
    # Reject bare CR (any CR not immediately followed by LF) and Unicode NEL/LS/PS
    # line breaks (U+0085, U+2028, U+2029) while preserving LF and CRLF support.
    LC_ALL=C awk -v mode="$inspect_mode" '
        BEGIN {
            nel = sprintf("%c%c", 194, 133)
            ls = sprintf("%c%c%c", 226, 128, 168)
            ps = sprintf("%c%c%c", 226, 128, 169)
        }
        function trim(s) {
            sub(/^[[:space:]]+/, "", s)
            sub(/[[:space:]]+$/, "", s)
            return s
        }
        function strip_comment_outside_quotes(s,    i, ch, in_sq, in_dq) {
            in_sq = 0; in_dq = 0
            for (i = 1; i <= length(s); i++) {
                ch = substr(s, i, 1)
                if (ch == "\047" && !in_dq) { in_sq = !in_sq; continue }
                if (ch == "\"" && !in_sq) {
                    if (i > 1 && substr(s, i - 1, 1) == "\\") continue
                    in_dq = !in_dq; continue
                }
                if (ch == "#" && !in_sq && !in_dq) {
                    if (i == 1 || substr(s, i - 1, 1) ~ /[[:space:]]/) {
                        return substr(s, 1, i - 1)
                    }
                }
            }
            return s
        }
        function parse_scalar_url(raw,    v, first) {
            v = trim(raw)
            if (v == "" || substr(v, 1, 1) ~ /[{[*&|>]/) return "\001INVALID"
            first = substr(v, 1, 1)
            if (first == "\"") {
                v = substr(v, 2)
                if (v !~ /"[[:space:]]*(#.*)?$/) return "\001INVALID"
                sub(/"[[:space:]]*(#.*)?$/, "", v)
                if (index(v, "\"") > 0) return "\001INVALID"
                return v
            }
            if (first == "\047") {
                v = substr(v, 2)
                if (v !~ /\047[[:space:]]*(#.*)?$/) return "\001INVALID"
                sub(/\047[[:space:]]*(#.*)?$/, "", v)
                if (index(v, "\047") > 0) return "\001INVALID"
                return v
            }
            v = trim(strip_comment_outside_quotes(v))
            if (v == "" || v ~ /[[:space:]]/) return "\001INVALID"
            return v
        }
        function fail_parse() {
            parse_err = 1
            exit 2
        }
        function flush_provider() {
            if (cur_prov != "") {
                prov_order[++prov_count] = cur_prov
                prov_url[cur_prov] = cur_url
                cur_prov = ""
                cur_url = ""
                cur_url_seen = 0
                after_url_field = 0
                field_indent = -1
            }
        }
        {
            sub(/\r$/, "")
            if (index($0, "\r") > 0 || index($0, nel) > 0 || index($0, ls) > 0 || index($0, ps) > 0) {
                fail_parse()
            }
        }
        /^[[:space:]]*(#|$)/ { next }
        # Reject YAML multi-document markers (`---` / `...`) anywhere at column 0.
        /^(---|\.\.\.)([[:space:]]|$)/ { fail_parse() }
        !seen_content {
            seen_content = 1
            # First non-comment line must start at column 0 (reject indented root mappings).
            if ($0 ~ /^[[:space:]]/) fail_parse()
        }
        /^[^[:space:]]/ {
            if (in_providers) {
                flush_provider()
                in_providers = 0
            }
            # Allow column-0 sequence items (`- ...`) under non-provider sections
            # (PyYAML dumps top-level lists like `proxy-groups:` / `rules:` at col 0).
            if (seen_top_key && $0 ~ /^-[[:space:]]/) next
            # Every top-level key must be an unquoted simple identifier (rejects quoted/escaped
            # keys, directives, flow root mappings, or explicit `?` keys).
            if ($0 !~ /^[A-Za-z0-9_-]+:([[:space:]]|$)/) fail_parse()
            seen_top_key = 1
            top_key = substr($0, 1, index($0, ":") - 1)
            if (top_key == "proxy-providers") {
                if (seen_providers) fail_parse()
                seen_providers = 1
                if ($0 !~ /^proxy-providers:[[:space:]]*(#.*)?$/) fail_parse()
                in_providers = 1
                prov_indent = -1
            }
            next
        }
        in_providers {
            if ($0 ~ /^\t/) fail_parse()
            match($0, /^[ ]+/)
            if (RLENGTH <= 0) fail_parse()
            indent = RLENGTH
            rest = substr($0, indent + 1)
            code = trim(strip_comment_outside_quotes(rest))
            if (code == "") next
            if (prov_indent < 0) prov_indent = indent
            if (indent < prov_indent) fail_parse()
            if (indent == prov_indent) {
                flush_provider()
                # Provider name must be an unquoted block-mapping key with no inline value.
                if (rest !~ /^[A-Za-z0-9_-]+:[[:space:]]*(#.*)?$/) fail_parse()
                key = substr(rest, 1, index(rest, ":") - 1)
                if (key in seen_prov) fail_parse()
                seen_prov[key] = 1
                cur_prov = key
                cur_url = ""
                cur_url_seen = 0
                after_url_field = 0
                field_indent = -1
                next
            }
            # Inside a provider mapping:
            if (cur_prov == "") fail_parse()
            if (field_indent < 0) field_indent = indent
            if (indent < field_indent) fail_parse()
            if (indent > field_indent) {
                # Reject YAML multiline folded continuation right after `url:`.
                if (after_url_field) fail_parse()
                next
            }
            # Direct provider field (`indent == field_indent`):
            after_url_field = 0
            if (rest !~ /^[A-Za-z0-9_-]+:([[:space:]]|$)/) fail_parse()
            fkey = substr(rest, 1, index(rest, ":") - 1)
            fval = substr(rest, index(rest, ":") + 1)
            if (fkey == "url") {
                if (cur_url_seen) fail_parse()
                parsed = parse_scalar_url(fval)
                if (parsed == "\001INVALID") fail_parse()
                cur_url = parsed
                cur_url_seen = 1
                after_url_field = 1
            }
            next
        }
        END {
            if (parse_err) exit 2
            if (in_providers) flush_provider()
            if (mode == "template" && !seen_providers) exit 2
            for (i = 1; i <= prov_count; i++) {
                p = prov_order[i]
                printf "%s\t%s\n", p, prov_url[p]
            }
        }
    ' "$inspect_file"
}

provider_url_from_summary() {
    summary_text=$1
    target_provider=$2
    printf '%s\n' "$summary_text" | awk -F '\t' -v target="$target_provider" '
        $1 == target { print $2; exit }
    '
}

summary_has_provider() {
    summary_text=$1
    target_provider=$2
    printf '%s\n' "$summary_text" | awk -F '\t' -v target="$target_provider" '
        $1 == target { found = 1; exit }
        END { exit found ? 0 : 1 }
    '
}

stage_provider_cache_invalidation() {
    cache_path=$1
    cache_name=$2

    [ -e "$cache_path" ] || [ -L "$cache_path" ] || return 0
    [ -f "$cache_path" ] || return 1
    mkdir -p "$provider_cache_backup_dir" || return 1
    cp -p "$cache_path" "$provider_cache_backup_dir/$cache_name" || return 1
}

restore_provider_caches() {
    [ "$provider_cache_transaction_started" = '1' ] || return 0

    if [ "$invalidate_sub_cache" = '1' ]; then
        rm -f "$sub_cache_path" || return 1
        if [ -f "$provider_cache_backup_dir/sub.yaml" ]; then
            mkdir -p "${sub_cache_path%/*}" || return 1
            cp -p "$provider_cache_backup_dir/sub.yaml" "$sub_cache_path" || return 1
        fi
    fi
    if [ "$invalidate_sub2_cache" = '1' ]; then
        rm -f "$sub2_cache_path" || return 1
        if [ -f "$provider_cache_backup_dir/sub2.yaml" ]; then
            mkdir -p "${sub2_cache_path%/*}" || return 1
            cp -p "$provider_cache_backup_dir/sub2.yaml" "$sub2_cache_path" || return 1
        fi
    fi
    provider_cache_transaction_started=0
}

provider_cache_has_nodes() {
    cache_path=$1

    [ -s "$cache_path" ] || return 1
    # Only confirms that at least one node exists; indentation style and
    # comments are not validity conditions (the core accepts both list forms).
    awk '
        /^[[:space:]]*proxies:[[:space:]]*/ {
            value = $0
            sub(/^[[:space:]]*proxies:[[:space:]]*/, "", value)
            sub(/^#.*$/, "", value)
            sub(/[[:space:]]+#.*$/, "", value)
            sub(/[[:space:]]+$/, "", value)
            if (value != "") {
                if (value ~ /^\[/ && value !~ /^\[[[:space:]]*\]$/) {
                    found = 1
                }
                exit
            }
            in_proxies = 1
            next
        }
        in_proxies && /^[[:space:]]*(#|$)/ { next }
        in_proxies && /^[[:space:]]*-([[:space:]]|$)/ {
            found = 1
            exit
        }
        in_proxies && /^[^[:space:]]/ { exit }
        END { exit found ? 0 : 1 }
    ' "$cache_path"
}

changed_provider_caches_ready() {
    if [ "$verify_sub_provider" = '1' ] && ! provider_cache_has_nodes "$sub_cache_path"; then
        return 1
    fi
    return 0
}

wait_for_changed_provider_caches() {
    provider_elapsed=0
    while ! changed_provider_caches_ready; do
        [ "$provider_elapsed" -lt "$provider_wait" ] || return 1
        sleep 1
        provider_elapsed=$((provider_elapsed + 1))
    done
}

failed_provider_names() {
    if [ "$verify_sub_provider" = '1' ] && ! provider_cache_has_nodes "$sub_cache_path"; then
        printf 'Sub'
    fi
}

resolve_runtime_dir() {
    candidate_dir=$1
    case "$candidate_dir" in
        /*) ;;
        *) return 1 ;;
    esac
    case "$candidate_dir" in
        */../*|*/./*|*/..|*/.) return 1 ;;
    esac
    while [ "$candidate_dir" != '/' ] && [ "${candidate_dir%/}" != "$candidate_dir" ]; do
        candidate_dir=${candidate_dir%/}
    done
    if [ -L "$candidate_dir" ] || [ -d "$candidate_dir" ]; then
        physical_dir=$(cd -P -- "$candidate_dir" 2>/dev/null && pwd -P) || return 1
    elif [ ! -e "$candidate_dir" ]; then
        parent_dir=${candidate_dir%/*}
        [ -n "$parent_dir" ] || parent_dir='/'
        base_name=${candidate_dir##*/}
        [ -n "$base_name" ] || return 1
        physical_parent=$(cd -P -- "$parent_dir" 2>/dev/null && pwd -P) || return 1
        case "$physical_parent" in
            /) physical_dir="/$base_name" ;;
            *) physical_dir="$physical_parent/$base_name" ;;
        esac
    else
        return 1
    fi
    case "$physical_dir" in
        ''|/|/tmp) return 1 ;;
        /*) printf '%s' "$physical_dir" ;;
        *) return 1 ;;
    esac
}

recover_deployment() {
    deploy_transaction_started=0
    if ! "$start_script" stop >/dev/null 2>&1; then
        deploy_keep_recovery=1
        log "回滚停止核心失败，未恢复配置或缓存；保留恢复材料：$deploy_tmp_dir；服务状态未确认" >&2
        return 1
    fi
    error_yaml_cleared=1
    if [ -n "$shellcrash_error_yaml" ] && { [ -e "$shellcrash_error_yaml" ] || [ -L "$shellcrash_error_yaml" ]; }; then
        deploy_keep_recovery=1
        preserved_error_yaml="$deploy_tmp_dir/error.yaml"
        if cp "$shellcrash_error_yaml" "$preserved_error_yaml" 2>/dev/null && chmod 600 "$preserved_error_yaml" 2>/dev/null; then
            log "已保留 ShellCrash 覆写失败现场：$preserved_error_yaml" >&2
            if ! rm -f "$shellcrash_error_yaml" 2>/dev/null; then
                error_yaml_cleared=0
                log "警告：无法清除旧的 $shellcrash_error_yaml，回滚后覆写状态可能无法准确区分" >&2
            fi
        else
            fallback_error_yaml="$shellcrash_error_yaml.proxy-config.$$"
            if mv "$shellcrash_error_yaml" "$fallback_error_yaml" 2>/dev/null; then
                chmod 600 "$fallback_error_yaml" 2>/dev/null || true
                log "警告：无法复制到 $preserved_error_yaml，已改名保护原覆写失败现场：$fallback_error_yaml" >&2
            else
                error_yaml_cleared=0
                log "警告：无法保存或移走 $shellcrash_error_yaml，保留原路径不删除：$shellcrash_error_yaml" >&2
            fi
        fi
    fi
    if [ "$had_previous_config" = '1' ]; then
        deploy_stage_path="$target_dir/.config.yaml.rollback.$$"
        if ! cp -p "$backup_path" "$deploy_stage_path" || ! mv -f "$deploy_stage_path" "$config_path" || ! restore_provider_caches; then
            deploy_keep_recovery=1
            log "回滚文件恢复失败；保留恢复材料：$deploy_tmp_dir；服务可能未运行" >&2
            return 1
        fi
        deploy_stage_path=''
        if [ "$error_yaml_cleared" != '1' ]; then
            deploy_keep_recovery=1
            log "已恢复上一份配置和 provider 缓存，但未能保护或清除 $shellcrash_error_yaml，为避免覆盖失败现场未重启旧配置；保留恢复材料：$deploy_tmp_dir；请检查后手动启动" >&2
            return 1
        fi
        if "$start_script" start >/dev/null 2>&1; then
            if [ -n "$shellcrash_error_yaml" ] && { [ -e "$shellcrash_error_yaml" ] || [ -L "$shellcrash_error_yaml" ]; }; then
                deploy_keep_recovery=1
                log "旧配置启动后再次检测到 ShellCrash 覆写失败（$shellcrash_error_yaml）；保留恢复材料：$deploy_tmp_dir；服务可能运行在基础配置" >&2
                return 1
            fi
            [ "$startup_wait" -eq 0 ] || sleep "$startup_wait"
            if [ -n "$shellcrash_error_yaml" ] && { [ -e "$shellcrash_error_yaml" ] || [ -L "$shellcrash_error_yaml" ]; }; then
                deploy_keep_recovery=1
                log "旧配置启动后再次检测到 ShellCrash 覆写失败（$shellcrash_error_yaml）；保留恢复材料：$deploy_tmp_dir；服务可能运行在基础配置" >&2
                return 1
            fi
            log '已恢复上一份配置和 provider 缓存，旧配置的启动命令已成功执行' >&2
            return 0
        fi
        deploy_keep_recovery=1
        log "旧配置启动失败，服务可能未运行；保留恢复材料：$deploy_tmp_dir" >&2
        return 1
    fi
    if ! restore_provider_caches; then
        deploy_keep_recovery=1
        log "首次部署的缓存恢复失败；保留恢复材料：$deploy_tmp_dir" >&2
        return 1
    fi
    log '没有可恢复的旧配置；核心已停止，保留新配置供排查，需要人工完成首次启动' >&2
    return 1
}

rollback_config() {
    fail "$1"
}

check_shellcrash_override_error() {
    if [ -n "$shellcrash_error_yaml" ] && { [ -e "$shellcrash_error_yaml" ] || [ -L "$shellcrash_error_yaml" ]; }; then
        rollback_config "ShellCrash 配置覆写失败并回退到基础配置（检测到 $shellcrash_error_yaml）"
    fi
}

if [ "$#" -ne 1 ]; then
    fail "用法：$0 /path/to/providers.env"
fi

env_file=$1
case "$env_file" in
    */*) ;;
    *) env_file="./$env_file" ;;
esac
[ -r "$env_file" ] || fail "无法读取私密参数文件：$env_file"

# Do not inherit process-check bypass from caller environment; require explicit opt-in inside providers.env.
SHELLCRASH_SKIP_PROCESS_CHECK='0'
# providers.env is a trusted, root-owned shell fragment. Keep it mode 600.
# shellcheck disable=SC1090
. "$env_file"

: "${SHELLCRASH_DIR:?providers.env 中必须设置 SHELLCRASH_DIR}"
: "${SUB_URL_1:?providers.env 中必须设置 SUB_URL_1}"
SUB_URL_2=${SUB_URL_2:-}

shellcrash_dir=${SHELLCRASH_DIR%/}
case "$shellcrash_dir" in
    /*) ;;
    *) fail 'SHELLCRASH_DIR 必须是绝对路径' ;;
esac
[ "$shellcrash_dir" != '/' ] || fail 'SHELLCRASH_DIR 不能是根目录'
[ -d "$shellcrash_dir" ] || fail "ShellCrash 目录不存在：$shellcrash_dir"

validate_subscription_url SUB_URL_1 "$SUB_URL_1"
if [ -n "$SUB_URL_2" ]; then
    fail '当前仅支持单订阅架构，请清空或移除 providers.env 中的 SUB_URL_2 后重试'
fi

template_url=${TEMPLATE_URL:-$DEFAULT_TEMPLATE_URL}
case "$template_url" in
    https://*) ;;
    *) fail 'TEMPLATE_URL 必须是 https:// URL' ;;
esac
command -v curl >/dev/null 2>&1 || fail '未找到 curl；模板下载需要 curl 的整次超时，当前配置未改动'

template_sha256=${TEMPLATE_SHA256:-}
if [ -n "$template_sha256" ]; then
    case "$template_sha256" in
        *[!0-9a-fA-F]*) fail 'TEMPLATE_SHA256 必须是 64 位十六进制 SHA-256 摘要' ;;
    esac
    [ "${#template_sha256}" -eq 64 ] || fail 'TEMPLATE_SHA256 必须是 64 位十六进制 SHA-256 摘要'
    template_sha256=$(printf '%s' "$template_sha256" | tr 'A-F' 'a-f')
    command -v sha256sum >/dev/null 2>&1 || fail '已设置 TEMPLATE_SHA256 但未找到 sha256sum，当前配置未改动'
fi

startup_wait=${SHELLCRASH_STARTUP_WAIT:-10}
case "$startup_wait" in
    ''|*[!0-9]*) fail 'SHELLCRASH_STARTUP_WAIT 必须是非负整数' ;;
esac

provider_wait=${SHELLCRASH_PROVIDER_WAIT:-60}
case "$provider_wait" in
    ''|*[!0-9]*) fail 'SHELLCRASH_PROVIDER_WAIT 必须是非负整数' ;;
esac

config_path=${SHELLCRASH_CONFIG_PATH:-$shellcrash_dir/yamls/config.yaml}
case "$config_path" in
    "$shellcrash_dir"/yamls/*) ;;
    *) fail 'SHELLCRASH_CONFIG_PATH 必须位于 SHELLCRASH_DIR/yamls/ 下' ;;
esac
case "$config_path" in
    */../*|*/./*|*/..|*/.) fail 'SHELLCRASH_CONFIG_PATH 不能包含 . 或 .. 路径段' ;;
esac

target_dir=${config_path%/*}
[ -d "$target_dir" ] || fail "配置目录不存在：$target_dir"

backup_path="$config_path.bak.proxy-config"

shellcrash_cfg="$shellcrash_dir/configs/ShellCrash.cfg"
command_env="$shellcrash_dir/configs/command.env"
start_script="$shellcrash_dir/start.sh"
[ -r "$shellcrash_cfg" ] || fail "找不到 ShellCrash 配置：$shellcrash_cfg"
[ -r "$command_env" ] || fail "找不到 ShellCrash 命令环境：$command_env"
[ -x "$start_script" ] || fail "ShellCrash 启动脚本不可执行：$start_script"

if grep -Eq '^disoverride=1[[:space:]]*$' "$shellcrash_cfg"; then
    fail '当前已禁用 ShellCrash 配置覆写；策略模板不能在该模式下直接运行'
fi

deploy_lock_dir="$shellcrash_dir/configs/.proxy-config-deploy.lock"
acquire_deploy_lock

had_previous_config=0
[ -f "$config_path" ] && had_previous_config=1

shellcrash_tmp_root=${SHELLCRASH_TMP_ROOT:-/tmp}
shellcrash_tmp_root=${shellcrash_tmp_root%/}
case "$shellcrash_tmp_root" in
    /*) ;;
    *) fail 'SHELLCRASH_TMP_ROOT 必须是绝对路径' ;;
esac
[ -n "$shellcrash_tmp_root" ] && [ "$shellcrash_tmp_root" != '/' ] || fail 'SHELLCRASH_TMP_ROOT 不能是根目录'
[ -d "$shellcrash_tmp_root" ] || fail "临时目录不存在：$shellcrash_tmp_root"
deploy_tmp_dir=$(mktemp -d "$shellcrash_tmp_root/proxy-config.XXXXXX") || fail '无法创建临时目录'

downloaded_template="$deploy_tmp_dir/config-router.template.yaml"
rendered_config="$deploy_tmp_dir/config-router.yaml"
replacement_script="$deploy_tmp_dir/replace.sed"

log '正在下载公开路由器策略模板……'
download_status=0
download_template "$template_url" "$downloaded_template" || download_status=$?
if [ "$download_status" -ne 0 ]; then
    fail "模板下载失败（curl 退出码 $download_status，28 为超时），当前配置未改动；若路由器无法访问模板地址，可临时设置 TEMPLATE_URL，见 mihomo/shellcrash/README.md"
fi
[ -s "$downloaded_template" ] || fail '下载到的模板为空，当前配置未改动'
if [ -n "$template_sha256" ]; then
    sha256_output=$(sha256sum <"$downloaded_template") || fail '计算模板 SHA-256 失败，当前配置未改动'
    actual_template_sha256=$(printf '%s' "$sha256_output" | awk '{print $1}' | tr 'A-F' 'a-f')
    [ "$actual_template_sha256" = "$template_sha256" ] || fail '下载到的模板 SHA-256 校验失败，当前配置未改动'
fi

placeholder_1_count=$(count_fixed_occurrences "$PLACEHOLDER_1" "$downloaded_template")
placeholder_2_count=$(count_fixed_occurrences "$PLACEHOLDER_2" "$downloaded_template")
[ "$placeholder_1_count" = '1' ] || fail '模板中的 SUB_URL_1 占位符数量不是 1'
[ "$placeholder_2_count" = '0' ] || fail '单订阅模板不应包含 SUB_URL_2 占位符'
template_provider_summary=$(inspect_proxy_providers template "$downloaded_template") || fail '单订阅模板的 proxy-providers 格式不受支持（仅支持标准块映射，禁止流式/显式键/锚点）'
template_providers=$(printf '%s\n' "$template_provider_summary" | awk -F '\t' 'NF { print $1 }')
[ "$template_providers" = 'Sub' ] || fail '单订阅模板的 proxy-providers 必须仅包含 Sub'
template_sub_url=$(provider_url_from_summary "$template_provider_summary" Sub)
[ "$template_sub_url" = "$PLACEHOLDER_1" ] || fail '单订阅模板的 Sub.url 必须为 SUB_URL_1 占位符'

escaped_sub_url_1=$(escape_sed_replacement "$SUB_URL_1")
printf 's|%s|%s|g\n' "$PLACEHOLDER_1" "$escaped_sub_url_1" >"$replacement_script"

sed -f "$replacement_script" "$downloaded_template" >"$rendered_config"
[ -s "$rendered_config" ] || fail '私密参数注入后配置为空'
if grep -Eq '__SUB_URL_[0-9]+__' "$rendered_config"; then
    fail '私密参数注入后仍有订阅占位符残留'
fi

old_provider_summary=''
if [ "$had_previous_config" = '1' ]; then
    old_provider_summary=$(inspect_proxy_providers existing "$config_path") || fail '无法可靠解析现有配置中的 proxy-providers（暂仅支持标准块映射格式），请先核查现有配置'
fi
new_provider_summary=$(inspect_proxy_providers template "$rendered_config") || fail '注入后的配置 proxy-providers 格式异常'
old_sub_url=$(provider_url_from_summary "$old_provider_summary" Sub)
new_sub_url=$(provider_url_from_summary "$new_provider_summary" Sub)
[ "$old_sub_url" = "$new_sub_url" ] || invalidate_sub_cache=1
if summary_has_provider "$old_provider_summary" Sub2; then
    invalidate_sub2_cache=1
fi
if [ "$invalidate_sub_cache" = '1' ] && [ -n "$new_sub_url" ]; then
    verify_sub_provider=1
fi

# Load ShellCrash's runtime and data directories without executing COMMAND.
# Clear caller TMPDIR so error.yaml detection only trusts an explicit value in command.env.
unset TMPDIR
# shellcheck disable=SC1090
. "$command_env"
shellcrash_runtime_dir=${TMPDIR:-/tmp/ShellCrash}
shellcrash_error_yaml=''
if [ -n "${TMPDIR:-}" ]; then
    if shellcrash_physical_tmpdir=$(resolve_runtime_dir "$TMPDIR"); then
        shellcrash_error_yaml="$shellcrash_physical_tmpdir/error.yaml"
    else
        log "警告：command.env 中的 TMPDIR（$TMPDIR）不适合作为独立运行目录，跳过 error.yaml 覆写回退检测" >&2
    fi
else
    log '警告：command.env 未显式定义 TMPDIR，跳过 error.yaml 覆写回退检测' >&2
fi
shellcrash_bind_dir=${BINDIR:-$shellcrash_dir}
provider_cache_dir="$shellcrash_bind_dir/cache/proxy-providers"
provider_cache_backup_dir="$deploy_tmp_dir/provider-cache-backup"
sub_cache_path="$provider_cache_dir/sub.yaml"
sub2_cache_path="$provider_cache_dir/sub2.yaml"
mihomo_bin=''
bootstrap_without_core=0

if [ -n "${MIHOMO_BIN:-}" ]; then
    mihomo_bin=$MIHOMO_BIN
    [ -x "$mihomo_bin" ] || fail "Mihomo/CrashCore 不可执行：$mihomo_bin"
elif [ -x "$shellcrash_runtime_dir/CrashCore" ]; then
    mihomo_bin="$shellcrash_runtime_dir/CrashCore"
elif [ -x "$shellcrash_bind_dir/CrashCore" ]; then
    mihomo_bin="$shellcrash_bind_dir/CrashCore"
elif [ -x "$shellcrash_bind_dir/CrashCore.raw" ]; then
    mihomo_bin="$shellcrash_bind_dir/CrashCore.raw"
elif [ -x "$shellcrash_bind_dir/CrashCore.upx" ]; then
    mihomo_bin="$shellcrash_bind_dir/CrashCore.upx"
elif command -v mihomo >/dev/null 2>&1; then
    mihomo_bin=$(command -v mihomo)
elif [ "$had_previous_config" = '0' ]; then
    bootstrap_without_core=1
    if [ -z "${SHELLCRASH_STARTUP_WAIT:-}" ]; then
        startup_wait=120
    fi
    log '全新安装未发现核心：使用已验证模板引导，核心将由 ShellCrash 首次启动时下载。'
else
    fail '已有配置但找不到可执行的 Mihomo/CrashCore；当前配置未改动'
fi

if [ "$bootstrap_without_core" = '0' ]; then
    log '正在使用设备上的 Mihomo 校验临时配置……'
    if ! "$mihomo_bin" -t -d "$shellcrash_bind_dir" -f "$rendered_config"; then
        fail 'Mihomo 配置校验失败，当前配置未改动'
    fi
fi

if [ -f "$config_path" ]; then
    deploy_backup_stage_path="$target_dir/.config.yaml.backup.$$"
    cp -p "$config_path" "$deploy_backup_stage_path"
    mv -f "$deploy_backup_stage_path" "$backup_path"
    deploy_backup_stage_path=''
fi

deploy_stage_path="$target_dir/.config.yaml.new.$$"
if [ "$had_previous_config" = '1' ]; then
    cp -p "$config_path" "$deploy_stage_path"
    cat "$rendered_config" >"$deploy_stage_path"
else
    cp "$rendered_config" "$deploy_stage_path"
    chmod 600 "$deploy_stage_path"
fi

# From the first service mutation onward, every non-successful exit restores
# the old state. Cache snapshots are completed before any cache is removed.
deploy_transaction_started=1
if [ "$invalidate_sub_cache" = '1' ] || [ "$invalidate_sub2_cache" = '1' ]; then
    log '检测到订阅来源变化，正在失效对应 provider 缓存……'
    if [ "$had_previous_config" = '1' ]; then
        "$start_script" stop || fail 'ShellCrash 停止命令失败'
    fi
    if [ "$invalidate_sub_cache" = '1' ]; then
        stage_provider_cache_invalidation "$sub_cache_path" sub.yaml || fail '无法备份 Sub provider 缓存'
    fi
    if [ "$invalidate_sub2_cache" = '1' ]; then
        stage_provider_cache_invalidation "$sub2_cache_path" sub2.yaml || fail '无法备份 Sub2 provider 缓存'
    fi
    provider_cache_transaction_started=1
    if [ "$invalidate_sub_cache" = '1' ]; then
        rm -f "$sub_cache_path"
    fi
    if [ "$invalidate_sub2_cache" = '1' ]; then
        rm -f "$sub2_cache_path"
    fi
fi

mv -f "$deploy_stage_path" "$config_path"
deploy_stage_path=''

if [ -n "$shellcrash_error_yaml" ]; then
    rm -f "$shellcrash_error_yaml" || rollback_config '无法清除陈旧的 ShellCrash error.yaml'
fi

log '配置已原子替换，正在通过 ShellCrash 启动服务……'
if ! "$start_script" start; then
    rollback_config 'ShellCrash 启动命令失败'
fi
check_shellcrash_override_error

[ "$startup_wait" -eq 0 ] || sleep "$startup_wait"
check_shellcrash_override_error

if [ "${SHELLCRASH_SKIP_PROCESS_CHECK:-0}" != '1' ] && command -v pidof >/dev/null 2>&1; then
    if ! pidof CrashCore >/dev/null 2>&1; then
        rollback_config 'ShellCrash 启动后未检测到 CrashCore 进程'
    fi
fi

if [ "$verify_sub_provider" = '1' ]; then
    log '正在确认变更后的订阅已生成有效 provider 节点缓存……'
    if ! wait_for_changed_provider_caches; then
        provider_failures=$(failed_provider_names)
        rollback_config "$provider_failures 订阅获取失败（未生成包含有效节点的 provider 缓存）；请检查机场后台是否已开启订阅导入或客户端导入开关、订阅链接是否有效，以及路由器能否访问机场订阅地址"
    fi
fi
check_shellcrash_override_error

deploy_transaction_started=0
provider_cache_transaction_started=0
log "ShellCrash 配置部署成功：$config_path"
