# AGENTS.md

本文件是本仓库给 AI 编码代理的唯一项目说明。用户以中文沟通，代码、命令、标识符保持英文。

## 项目与角色

自用代理配置的**公开**仓库：一份共享规则源生成四条客户端线，设备通过 raw / jsDelivr 远程拉取规则、snippet 和插件。

| 线 | 目录 | 设备 |
|---|---|---|
| Quantumult X（备用） | `quantumultx/` | iPhone、iPad |
| Loon（主力） | `loon/` | iPhone、iPad |
| Surge（2026-10-24 起冻结） | `surge/` | iPhone |
| Mihomo | `mihomo/verge/`（Clash Verge Rev）、`mihomo/shellcrash/`（路由器） | Windows、路由器 |

共享：`rules/`（规则源）、`mihomo/rules/`（Verge 与路由器共用）、`scripts/`、`tests/`、`docs/design.md`。各端用法见各自 `README.md`，根 README 只做导航。

## 按需路由（改什么 → 先看哪份文件/测试）

| 改动类型 | 先读文档 / 真值源 | 核心守卫测试 / 脚本 |
|---|---|---|
| 自维护规则集 | `rules/local_rules.yaml`、`rules/README.md` | `scripts/build_rules.py`、`tests/test_rules_manifest_closure.py` |
| 策略组与地区组 | `mihomo/verge/config.yaml`、`docs/design.md` | `tests/test_us_group_failclosed.py`、`tests/test_region_groups.py` |
| QX / Loon 模板与插件 | `quantumultx/README.md`、`loon/README.md` | `tests/test_qx_config.py`、`tests/test_loon_config.py`、`scripts/build_loon_plugins.py` |
| Surge 规则层（模块已冻结） | `surge/README.md`、`surge/proxy-config.conf` | `tests/test_surge_config.py`、`scripts/check_reject_conflicts.py` |
| Mihomo / ShellCrash 路由与部署 | `mihomo/verge/README.md`、`mihomo/shellcrash/README.md` | `tests/test_rule_provider_scope.py`、`tests/test_deploy_shellcrash.py` |
| iPhone 实机网络排查 | `docs/netdiag.md` | `scripts/netdiag.py`、`tests/test_netdiag*.py` |

## 真值源、生成链与提交前检查

- **规则真值**：只改 `rules/*.yaml` 与 `rules/local_rules.yaml`，跑 `python3 scripts/build_rules.py` 生成 `mihomo/rules/*.yaml`、`quantumultx/filter/repo.snippet`、`loon/rules/*.list`、`surge/rules/*.list`（含 `reject_allow.list`）。新增规则集还须在 `loon/bootstrap.example.conf` 的 `[Remote Rule]` 与 `surge/proxy-config.conf` 的 `[Rule]` 各加一行；Loon 与 Surge 不支持 `domain_regex`。
- **Mihomo 真值**：策略唯一来源是 `mihomo/verge/config.yaml`；`config-single.yaml` 与 `mihomo/shellcrash/config-router*.template.yaml` 由 `python3 scripts/build_router_config.py` 生成。**生成物不手改**；`loon/rules/geoip_cn.list` 为手工文件。
- **唯一提交前检查**：仓库根目录执行 `sh scripts/check_all.sh`（CI 共用，新增检查只加在此处；以退出码为准，末尾输出 `all checks passed`）。离线迭代可用 `--offline` 跳过 3 项联网校验（设 `PROXY_CONFIG_QX_PARSER` 时仍跑 `tests/test_resource_parser.py`），但提交前与 CI 须跑无参数全量；`tests/test_shellcrash_override.py` 依赖固定版本核心/mmdb/覆写脚本（见 `.github/workflows/validate.yml`），由 CI 运行。禁止 `cmd || echo` 等吞错写法。
- **发布路径**：改名或移动已发布路径前，必须给出旧→新映射、仓库与设备引用清单及发布/切换/回滚步骤；默认保留兼容期，仅用户明确接受旧路径失效才直接切换并记录未迁移设备。合并前不请求新路径 jsDelivr `@main`（会缓存 404），用 `@<完整提交 SHA>` 验证。

## 跨端约定与实机红线（不“补齐”有意差异）

- **策略组**：三端 32 个基础组同名（QX/Loon 同序，Mihomo 3–14 位固定，见 `tests/test_us_group_failclosed.py`）；双订阅模式下 `Sub2` 严格隔离为仅美区兜底可用（在 provider 级剔除高倍率节点，Mihomo 显式定义 `GLOBAL` 组将 `DIRECT` 置首且不直接引用 provider），其余全部策略组只用 `Sub`（Mihomo `use: [Sub]`、Loon `Sub`、QX `resource-tag-regex=^Sub$`）。`🇺🇸 美国节点` 按各客户端原生能力实现：Mihomo 采用单层 `fallback`（`proxies: [REJECT]` 保 fail-closed、`use: [Sub, Sub2]` 按序优先 `Sub` 并在全失效时自动切 `Sub2` 1x，单订阅生成物自动缩为 `use: [Sub]`；**禁止**外层 `fallback` 嵌套含 `REJECT` 的内层 `url-test`，Mihomo v1.19.31 实测会冷启动锁死在 `REJECT`）；Loon `fallback` 不支持嵌套策略组，直接按序引用 `US_Sub1_Filter, US_Sub2_Filter` 实现自动主备故障转移（保持 32 基础组）；QX `available` 仅接受节点且仅支持单个 `resource-tag-regex`，采用原生 `static` 嵌套两美区 `url-latency-benchmark` 子组（默认首位 `🇺🇸 美国 · Sub1自动`，一键手切 `🇺🇸 美国 · Sub2兜底`，两子组排在 32 基础组之后、`· 自动` ssid 组之前）。Mihomo `Sub`/`Sub2` 均在 provider 级设 `health-check: { enable: false, timeout: 3000 }`（避免 provider 同 URL 探测屏蔽组级 `interval: 180` 或回退默认 5000ms 超时），由 `lazy: true` 策略组统一以 `https://www.gstatic.com/generate_204`、`interval=180`、`tolerance=80` 驱动；从旧 `select` 或嵌套结构升级至单层 `fallback` 时须清理 `🇺🇸 美国节点` 失效 `store-selected` 固定选择缓存（`DELETE /proxies/%F0%9F%87%BA%F0%9F%87%B8%20%E7%BE%8E%E5%9B%BD%E8%8A%82%E7%82%B9`，路由器由 `deploy.sh` 在 `SHELLCRASH_RECONCILE_WAIT` 窗口内轮询并自动清理）。QX/Loon 另有 16 个「· 自动」ssid 包装组（清单唯一来源 `scripts/build_rules.py` 的 `HOME_AUTO_GROUPS`，在家 DIRECT、外出走同名基础组，全程规则模式不用 `ssid-trigger` / `running_mode_trigger` / `ssid_suspended_list`）；Surge 31 组已冻结（维持单层 `select` 美区组、无美区双子组、无包装组与 `🛡️ 安全防护`）。QX `🌏 全球加速` 有意不挂规则，ProxyLite 不移植到 QX。
- **去广告与图标**：QX/Loon 能力相近、原生优先、不禁止墨鱼、每 App/服务每端单启用专用入口（仅开屏可合入共用补充，阿里系 amdc 独立，QX 混合资源双段加载算一个入口）；图标（`#!icon` / `img-url`）只用小 PNG 不用 GIF（560 KB 动图曾致 Loon 插件页转圈），由 `build_loon_plugins.py` 的 `ICONS` 管理。
- **上游固定与脚本审核**：公开资源与脚本固定完整提交；无提交可固定的个人站点仅用审核后冻结副本，文件头记录抓取日期与 SHA-256；托管脚本相对上游的修改须在文件头说明并配回归测试；带脚本的新来源须另行审核；新 Loon 插件在模板默认 `enabled=false`，真机验收后再改默认值。
- **Quantumult X**：无 `no-resolve`，故 bm7 `Cloudflare.list` / `Amazon.list` 用解析器 `#out=IP-CIDR+IP6-CIDR+IP-ASN&ntf=0` 去 IP（关键词区分大小写）；丢弃 UDP 443（QUIC）、`fallback_udp_policy = reject`、不设 `no-ipv6`；B 站用冻结托管 `bilibili_ad.conf` + `bilibili_json-safe.js`，不跟上游；测速组空闲停在首节点属正常。其余校验见 `tests/test_qx_config.py`。
- **Loon**：同阶段命中的 Rewrite 按序全部执行可叠加（QX 首次命中即停），Script-Hub 转换后须核对重叠效果；`GEOIP,CN` 须作最后一条远程规则（`loon/rules/geoip_cn.list`）；`kelee.one` 巡检须用完整 iOS Loon UA（短 UA 曾 403），但为 Surge 选源时禁止伪装 Loon UA 抓取仅向 Loon 提供的脚本；重存配置会去逗号后空格，比对设备前先统一格式。其余校验见 `tests/test_loon_config.py`。
- **Surge（2026-10-24 起冻结）**：冻结 App 改写模块（`SOURCES` 与 `converted/` 保持不动），规则层（`surge/rules/`、`proxy-config.conf`）与测试照常维护；若 QX/Loon 首次与 Surge 产生差异，将断言拆成两端一致 + Surge 冻结基线，不改冻结模块。规则按序匹配，末尾解析区前 RULE-SET/IP 须带 `no-resolve`（`reject_allow.list` 为纯域名例外）；`home-direct` 排在含 REJECT 模块之后；机场 DNS 走本地模块 `airport-dns.sgmodule`。细节与 `SHARED_MITM` 见 `surge/README.md` 与 `tests/test_surge_config.py`。
- **Mihomo / ShellCrash**：DAZN/Cloudflare/Amazon 只用域名规则、不用 GlobalMedia；`verge/config.yaml` 规则分域名段（全带 `no-resolve`）与 `GEOIP,CN` 前 IP 兜底段（见 `tests/test_rule_provider_scope.py`）。路由器只管策略与规则，端口/DNS/TUN/sniffer/防火墙归 ShellCrash（sniffer 保持开启）；已知限制：不支持 UDP 的节点会跳过规则继续匹配。
- **路由器部署与回滚**：路由器访 raw 不稳，部署 `TEMPLATE_URL` 指向 jsDelivr 固定 SHA 并后台运行，独立结果目录记退出码与完成标记，`start-stop-daemon` 必须带 `-m -p`。长期回滚用部署前固定备份，`yamls/config.yaml.bak.proxy-config` 每次部署覆盖不可作长期回滚点。

## 工作流程

- **工作区与交接**：工作区与 worktree 准入遵循全局 `core.md`。只做当前任务最小改动，范围外问题记为后续事项。跨会话交接使用共享 Skill `task-handoff`，记录目标、约束、改动与依据、受审版本或差异、已跑验证与复跑命令、待办。向 `.local/` 落盘报告或证据须获用户授权。
- **审核与合并门禁**：先查清写方案、实现并验证。本仓为高敏公开仓，显式覆盖全局 `core.md` §4 低风险豁免——所有提交前均须独立只读审校 `APPROVE`（优先跨模型/异构审校，默认复用当前工作区且写者停手，不另开 worktree；结论 `APPROVE` / `REQUEST CHANGES`），**审核通过前不 commit、不 push**。涉及凭据、MitM、证书、部署与回滚、权限或 CI 安全时，须核对风险、验证证据与回滚条件。通过后经用户当次明确授权，在功能分支按 Conventional Commits 提交、推送并开 PR（遵循 2B 公开仓强制 PR）。CI 全绿且用户当次明确授权后合并；合并前核对 PR head 与受审版本一致（squash 与删分支按当次授权）。
- **操作与授权边界**：审核时需要写入的验证放隔离副本；向 `.local/` 落盘报告或证据须获用户授权；联网与升权按当前环境的授权边界执行。
- **设备操作与网络排查**：涉及设备（QX、Loon iCloud、Verge 副本、路由器）先备份、写入前核哈希，只替换必要行，保留订阅/MitM/选节点/本地覆写，结论须可复验。排查 iPhone 网络问题先用 `scripts/netdiag.py status` 与 `collect --since <窗口>` 取数据，不让用户截图转述；边界与 Loon 局域网诊断插件见 `docs/netdiag.md`（Surge 冻结后其 HTTP API 不可用）。
- **本机档案与云端哨兵**：经用户授权落盘的报告放 `.local/<router|qx|loon|repo>/<YYYY-MM-DD>-<topic>/`（`PLAN*.md`、`REVIEW*.md`、`evidence/`、`rollback/`）。动手前先看 `.local/README.md` 的结构约定与活跃任务段（历史归档索引按需检索）；若 `.local/README.md` 不存在即为云端会话或新克隆，**不创建 `.local/` 及其中文件**，方案和报告直接写进回复（设备文件在云端同样不可用）。
- **辅助产物放置**：不入 Git 的项目专用临时脚本/依赖/虚拟环境/日志/PR 草稿/取证归档到 `.local/<area>/<日期-主题>/`，跨任务复用放 `.local/tools/`；多项目通用工具按全局约定不入本仓、不散落 `~`。临时文件用 `tempfile.TemporaryDirectory()` 或 `.local/` 子目录，任务结束前清理（不在 `/tmp` 遗留）；云端会话不建 `.local/`，放系统临时目录并在交付结论后删除。
- **放置例外与迁移**：例外仅限系统或工具规定位置：`~/.ssh/`、systemd 用户单元、`docs/netdiag.md` 规定的 netdiag 目录，以及现有 `~/.local/share/ios-netdiag/venv`（下次重建时按原版本迁至 `.local/tools/`、同步更新配置与服务单元，验收前保留旧环境）。

## 隐私与安全（公开仓库）

- 不提交：订阅 URL / token、MitM passphrase / p12 / 证书、`*/bootstrap.conf`、`mihomo/shellcrash/providers.env`、Cookie、API Key；仓库内只用占位符。
- 机场名称、机场 DoH、节点域名、家庭 SSID 不进仓库、提交说明或 PR 描述，只在设备本地写入。
- `.local/` 是本机档案（Git 忽略），含设备原始日志和私密配置，**绝不提交或推送到公开 GitHub 仓库**；仅经 `kb-sync` 脱敏门禁通过的终稿报告（`PLAN`/`REVIEW`/`CLOSEOUT`/`RESEARCH` 等）允许镜像至个人私有知识库 Vault；打印设备配置差异时须脱敏（含 `+`/`-` 行）。
- 不确定用途的服务和文件先查依赖并告知用户，不擅自关闭或删除；破坏性操作前备份；`chmod` 不用通配符（目录 700，文件按名或 `find -type f`）。
