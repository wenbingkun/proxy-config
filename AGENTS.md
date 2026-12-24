# AGENTS.md

本文件是本仓库给 AI 编码代理的唯一项目说明。用户以中文沟通，代码、命令、标识符保持英文。

## 项目与角色

自用代理配置的**公开**仓库：一份共享规则源生成四条客户端线，设备通过 raw / jsDelivr 远程拉取规则、snippet 和插件。**2026-12-24 起仅积极维护 Loon 与 ShellCrash 两条主力线**；Quantumult X、Clash Verge Rev（Windows）与 Surge 均已冻结。

| 线 | 目录 | 设备 |
|---|---|---|
| Loon（主力） | `loon/` | iPhone、iPad |
| ShellCrash（主力） | `mihomo/shellcrash/`（策略生成源仍在 `mihomo/verge/config.yaml`） | 路由器 |
| Quantumult X（2026-12-24 起冻结） | `quantumultx/` | iPhone、iPad |
| Clash Verge Rev（2026-12-24 起冻结） | `mihomo/verge/` | Windows |
| Surge（2026-10-24 起冻结） | `surge/` | iPhone |

共享：`rules/`（规则源）、`mihomo/rules/`（ShellCrash 主用，Verge 冻结共用）、`scripts/`、`tests/`、`docs/design.md`。各端用法见各自 `README.md`，根 README 只做导航。

## 按需路由（改什么 → 先看哪份文件/测试）

| 改动类型 | 先读文档 / 真值源 | 核心守卫测试 / 脚本 |
|---|---|---|
| 自维护规则集 | `rules/local_rules.yaml`、`rules/README.md` | `scripts/build_rules.py`、`tests/test_rules_manifest_closure.py` |
| 策略组与地区组 | `mihomo/verge/config.yaml`、`docs/design.md` | `tests/test_us_group_failclosed.py`、`tests/test_region_groups.py` |
| Loon 模板与插件（QX 已冻结） | `loon/README.md`、`quantumultx/README.md` | `tests/test_loon_config.py`、`scripts/build_loon_plugins.py`、`tests/test_qx_config.py` |
| Surge 规则层（模块已冻结） | `surge/README.md`、`surge/proxy-config.conf` | `tests/test_surge_config.py`、`scripts/check_reject_conflicts.py` |
| Mihomo / ShellCrash 路由与部署（Verge 客户端已冻结） | `mihomo/shellcrash/README.md`、`mihomo/verge/README.md` | `tests/test_rule_provider_scope.py`、`tests/test_deploy_shellcrash.py` |
| iPhone 实机网络排查 | `docs/netdiag.md` | `scripts/netdiag.py`、`tests/test_netdiag*.py` |

## 真值源、生成链与提交前检查

- **规则真值**：只改 `rules/*.yaml` 与 `rules/local_rules.yaml`，跑 `python3 scripts/build_rules.py` 生成 `mihomo/rules/*.yaml`、`quantumultx/filter/repo.snippet`、`loon/rules/*.list`、`surge/rules/*.list`（含 `reject_allow.list`）。新增规则集还须在 `loon/bootstrap.example.conf` 的 `[Remote Rule]` 与 `surge/proxy-config.conf` 的 `[Rule]` 各加一行；Loon 与 Surge 不支持 `domain_regex`。
- **Mihomo 真值**：策略唯一来源仍为 `mihomo/verge/config.yaml`（单订阅 `Sub`；Windows Clash Verge Rev 客户端已于 2026-12-24 冻结，该文件现仅作为路由器模板的上游生成源维护）；`mihomo/shellcrash/config-router.template.yaml` 由 `python3 scripts/build_router_config.py` 生成。**生成物不手改**；`loon/rules/geoip_cn.list` 为手工文件。
- **唯一提交前检查**：仓库根目录执行 `sh scripts/check_all.sh`（CI 共用，新增检查只加在此处；以退出码为准，末尾输出 `all checks passed`）。离线迭代可用 `--offline` 跳过 3 项联网校验（设 `PROXY_CONFIG_QX_PARSER` 时仍跑 `tests/test_resource_parser.py`），但提交前与 CI 须跑无参数全量；`tests/test_shellcrash_override.py` 依赖固定版本核心/mmdb/覆写脚本（见 `.github/workflows/validate.yml`），由 CI 运行。禁止 `cmd || echo` 等吞错写法。
- **发布路径**：改名或移动已发布路径前，必须给出旧→新映射、仓库与设备引用清单及发布/切换/回滚步骤；默认保留兼容期，仅用户明确接受旧路径失效才直接切换并记录未迁移设备。合并前不请求新路径 jsDelivr `@main`（会缓存 404），用 `@<完整提交 SHA>` 验证。

## 跨端约定与实机红线（不“补齐”有意差异）

- **策略组**：三端 32 个基础组同名（QX/Loon 同序，Mihomo 3–14 位固定，见 `tests/test_us_group_failclosed.py`），统一采用单订阅架构（Mihomo 仅保留 `Sub`、显式定义 `GLOBAL` 组将 `DIRECT` 置首且不直接引用 provider；Loon/QX 模板不硬编码订阅名或 `Sub2`）。`🇺🇸 美国节点` 三端统一为手动固定选择（Mihomo `select` + `proxies: [REJECT]` 保 fail-closed + `use: [Sub]`、Loon `select` + `US_Filter`、QX `static` + `server-tag-regex`），避免按列表顺序锁死首位低质节点或频繁跳出口 IP。自动测速与故障转移组统一以 `https://www.gstatic.com/generate_204`（QX `server_check_url` 仅支持 `http://`，用 `http://www.gstatic.com/generate_204`）、`interval=180`、`timeout=3000`、`tolerance=80` 驱动（Mihomo `Sub` 在 provider 级设 `health-check: { enable: false, timeout: 3000 }`，由 `lazy: true` 策略组统一探测，`max-failed-times: 2`）。Loon（及冻结的 QX）另有 16 个「· 自动」ssid 包装组（清单唯一来源 `scripts/build_rules.py` 的 `HOME_AUTO_GROUPS`，在家 DIRECT、外出走同名基础组，全程规则模式不用 `ssid-trigger` / `running_mode_trigger` / `ssid_suspended_list`）；Surge 31 组已冻结（维持单层 `select` 美区组、无包装组与 `🛡️ 安全防护`）。2026-12-24 起日常策略演进以 Loon 与 ShellCrash 为主；若后续与冻结的 QX / Surge 产生首次差异，拆断言保主力端与冻结基线，不强行维护冻结端专属逻辑。QX `🌏 全球加速` 有意不挂规则，ProxyLite 不移植到 QX。
- **去广告与图标**：日常仅积极维护 Loon（QX 与 Surge 均已冻结，不再要求跟进），原生优先、不禁止墨鱼、每 App/服务每端单启用专用入口（仅开屏可合入共用补充，阿里系 amdc 独立）；`quantumultx/scripts/` 中被 Loon 插件引用的托管脚本仍随 Loon 维护；图标（`#!icon` / `img-url`）只用小 PNG 不用 GIF（560 KB 动图曾致 Loon 插件页转圈），由 `build_loon_plugins.py` 的 `ICONS` 管理。
- **上游固定与脚本审核**：公开资源与脚本固定完整提交；无提交可固定的个人站点仅用审核后冻结副本，文件头记录抓取日期与 SHA-256；托管脚本相对上游的修改须在文件头说明并配回归测试；带脚本的新来源须另行审核；新 Loon 插件在模板默认 `enabled=false`，真机验收后再改默认值。
- **Quantumult X（2026-12-24 起冻结）**：停止新增或更新 QX 专用重写/去广告适配、模板演进、设备同步与真机验收；`quantumultx/filter/repo.snippet` 与现有校验测试继续由生成链保活（若后续与 Loon 产生首次差异，拆断言保 Loon 与冻结基线，不改冻结重写）；**`quantumultx/scripts/` 下被 Loon 插件共用的托管脚本仍随 Loon 正常维护，不属于冻结闭包**。原有技术基线：无 `no-resolve`（bm7 `Cloudflare.list` / `Amazon.list` 用解析器 `#out=IP-CIDR+IP6-CIDR+IP-ASN&ntf=0` 去 IP，区分大小写）、丢弃 UDP 443（QUIC）、`fallback_udp_policy = reject`、不设 `no-ipv6`、B 站用冻结托管 `bilibili_ad.conf` + `bilibili_json-safe.js`（不跟上游）、测速组空闲停在首节点属正常。其余校验见 `tests/test_qx_config.py`。
- **Loon**：同阶段命中的 Rewrite 按序全部执行可叠加（QX 首次命中即停），Script-Hub 转换后须核对重叠效果；`GEOIP,CN` 须作最后一条远程规则（`loon/rules/geoip_cn.list`）；`kelee.one` 巡检须用完整 iOS Loon UA（短 UA 曾 403），但为 Surge 选源时禁止伪装 Loon UA 抓取仅向 Loon 提供的脚本；重存配置会去逗号后空格，比对设备前先统一格式。其余校验见 `tests/test_loon_config.py`。
- **Surge（2026-10-24 起冻结）**：冻结 App 改写模块（`SOURCES` 与 `converted/` 保持不动），规则层（`surge/rules/`、`proxy-config.conf`）与测试照常维护；若主力端首次与 Surge 产生差异，将断言拆成主力端 + Surge 冻结基线，不改冻结模块。规则按序匹配，末尾解析区前 RULE-SET/IP 须带 `no-resolve`（`reject_allow.list` 为纯域名例外）；`home-direct` 排在含 REJECT 模块之后；机场 DNS 走本地模块 `airport-dns.sgmodule`。细节与 `SHARED_MITM` 见 `surge/README.md` 与 `tests/test_surge_config.py`。
- **Mihomo / ShellCrash（Clash Verge Rev 2026-12-24 起冻结）**：Windows Clash Verge Rev 客户端已停用并冻结，不再做 Windows 设备同步、客户端开关调优、Windows 进程规则演进或真机验收；`mihomo/verge/config.yaml` 仅保留作为 ShellCrash 路由器策略模板的上游生成源（零路径变更，后续调整只服务于路由器）。DAZN/Cloudflare/Amazon 只用域名规则、不用 GlobalMedia；`verge/config.yaml` 规则分域名段（全带 `no-resolve`）与 `GEOIP,CN` 前 IP 兜底段（见 `tests/test_rule_provider_scope.py`）。路由器只管策略与规则，端口/DNS/TUN/sniffer/防火墙归 ShellCrash（sniffer 保持开启）；已知限制：不支持 UDP 的节点会跳过规则继续匹配。
- **路由器部署与回滚**：路由器访 raw 不稳，部署 `TEMPLATE_URL` 指向 jsDelivr 固定 SHA 并后台运行，独立结果目录记退出码与完成标记，`start-stop-daemon` 必须带 `-m -p`。长期回滚用部署前固定备份，`yamls/config.yaml.bak.proxy-config` 每次部署覆盖不可作长期回滚点。

## 工作流程

- **工作区与交接**：工作区与 worktree 准入遵循全局 `core.md`。只做当前任务最小改动，范围外问题记为后续事项。跨会话交接使用共享 Skill `task-handoff`，记录目标、约束、改动与依据、受审版本或差异、已跑验证与复跑命令、待办。向 `.local/` 落盘报告或证据须获用户授权。
- **审核与合并门禁**：先查清写方案、实现并验证。本仓为高敏公开仓，显式收紧全局 `core.md` §4 低风险豁免——仅当改动全部为非运行态纯文档（`*.md`）且不触碰 `rules/`、客户端模板、脚本、测试、CI 或安全参数，并在本地通过 `sh scripts/check_all.sh` 校验时可免独立只读审校；其余所有提交前均须经独立只读审校 `APPROVE`（优先跨模型/异构审校，默认复用当前工作区且写者停手，不另开 worktree；结论 `APPROVE` / `REQUEST CHANGES`），**审核通过前不 commit、不 push**。涉及凭据、MitM、证书、部署与回滚、权限或 CI 安全时，须核对风险、验证证据与回滚条件。通过后经用户当次明确授权，在功能分支按 Conventional Commits 提交、推送并开 PR（遵循 2B 公开仓强制 PR）。CI 全绿且用户当次明确授权后合并；合并前核对 PR head 与受审版本一致（squash 与删分支按当次授权）。
- **操作与授权边界**：审核时需要写入的验证放隔离副本；向 `.local/` 落盘报告或证据须获用户授权；联网与升权按当前环境的授权边界执行。
- **设备操作与网络排查**：涉及设备（Loon iCloud、路由器；QX 与 Windows Verge 已冻结停用）先备份、写入前核哈希，只替换必要行，保留订阅/MitM/选节点/本地覆写，结论须可复验。排查 iPhone 网络问题先用 `scripts/netdiag.py status` 与 `collect --since <窗口>` 取数据，不让用户截图转述；边界与 Loon 局域网诊断插件见 `docs/netdiag.md`（Surge 冻结后其 HTTP API 不可用）。
- **节点探测与防限速**：仅约束代理主动发起的节点测试（客户端既有自动健康检查、`check_all.sh`、`check_remote_resources.py` 与 `netdiag` 常规采集按原流程，不得借 `netdiag get` 变相扫测）。所有主动测试以不触发高并发、大负载限速或风控为前提，跨命令、设备与子代理统一串行（`concurrency=1`），相邻主动探测调用间隔 ≥2 秒（含跨节点、目标与轮次）；禁止默认扫订阅、调用组级/Provider 级批量测速或客户端一键测速（GET 也可触发内核并发探测），并始终禁止高并发突发压测。执行上优先基于现有工具与内核能力（先读 Mihomo `/proxies`、`/providers/proxies`、`/connections`、服务/隧道既有指标日志与 `scripts/netdiag.py`，证据不足再调内核单节点接口如 `/providers/proxies/<provider>/<name>/healthcheck` 或 `curl -w`）；现有能力不足以定位问题时，可在同等安全边界内按需补充轻量额外测试。默认免授权档为每任务跨命令、设备与子代理累计 ≤3 个节点、每节点每目标 ≤3 轮、≤12 次探测调用（每节点每目标每轮各计 1 次，单发校验计入预算、有效则兼作首个样本；含 `unified-delay` 等内核追加请求按上界预留，合计 ≤24 次小请求），不得超出任一上限。
- **探测有效性、负载与授权**：测试须能反映节点与网络的真实情况：目标须对齐真实故障（通用连通看 `generate_204`，特定服务慢/断连须测同目标轻量端点如 `/health`、`HEAD`，同 CDN/ASN 的轻量端点如 `cdn-cgi/trace` 仅作旁证，必要时辅以端到端 `curl -w` 拆解 `dns/tcp/tls/ttfb` 或按需补充协议/路径定向测试）；多轮或额外测试前先单发 1 次校验接口与解析正确，避免把脚本错误或 404 当丢包；结论须给出目标、样本数、成功率及成功样本的中位数与极值（无成功样本则注明），低样本仅作初筛，不硬下稳定性定论。默认仅用零正文或 KB 级端点，设硬超时与请求上限，禁止自动重试；单节点连续两次超时即停测该节点，脚本错误、疑似限流或跨节点连续异常立即中止整个主动探测任务并报告。限量、高倍率、共享线路优先只读；此类线路多轮验证，以及为测真实丢包/抖动需扩大样本（如 5–10 轮或 >3 节点）、批量、带宽、大文件、长连接保活、非 HTTP(S) 主动探测（含 ICMP、独立 TCP/UDP 探测及路径追踪；常规 `curl -w` 阶段计时仍按默认档）或流媒体解锁等额外测试，须先说明节点范围、目标、轮数、时长与预估流量，获用户当次明确授权后再串行执行。
- **本机档案与云端哨兵**：经用户授权落盘的报告放 `.local/<router|qx|loon|repo>/<YYYY-MM-DD>-<topic>/`（`PLAN*.md`、`REVIEW*.md`、`evidence/`、`rollback/`）。动手前先看 `.local/README.md` 的结构约定与活跃任务段（历史归档索引按需检索）；若 `.local/README.md` 不存在即为云端会话或新克隆，**不创建 `.local/` 及其中文件**，方案和报告直接写进回复（设备文件在云端同样不可用）。
- **辅助产物放置**：不入 Git 的项目专用临时脚本/依赖/虚拟环境/日志/PR 草稿/取证归档到 `.local/<area>/<日期-主题>/`，跨任务复用放 `.local/tools/`；多项目通用工具按全局约定不入本仓、不散落 `~`。临时文件用 `tempfile.TemporaryDirectory()` 或 `.local/` 子目录，任务结束前清理（不在 `/tmp` 遗留）；云端会话不建 `.local/`，放系统临时目录并在交付结论后删除。
- **放置例外与迁移**：例外仅限系统或工具规定位置：`~/.ssh/`、systemd 用户单元、`docs/netdiag.md` 规定的 netdiag 目录，以及现有 `~/.local/share/ios-netdiag/venv`（下次重建时按原版本迁至 `.local/tools/`、同步更新配置与服务单元，验收前保留旧环境）。

## 隐私与安全（公开仓库）

- 不提交：订阅 URL / token、MitM passphrase / p12 / 证书、`*/bootstrap.conf`、`mihomo/shellcrash/providers.env`、Cookie、API Key；仓库内只用占位符。
- 机场名称、机场 DoH、节点域名、家庭 SSID 不进仓库、提交说明或 PR 描述，只在设备本地写入。
- `.local/` 是本机档案（Git 忽略），含设备原始日志和私密配置，**绝不提交或推送到公开 GitHub 仓库**；仅经 `kb-sync` 脱敏门禁通过的终稿报告（`PLAN`/`REVIEW`/`CLOSEOUT`/`RESEARCH` 等）允许镜像至个人私有知识库 Vault；打印设备配置差异时须脱敏（含 `+`/`-` 行）。
- 不确定用途的服务和文件先查依赖并告知用户，不擅自关闭或删除；破坏性操作前备份；`chmod` 不用通配符（目录 700，文件按名或 `find -type f`）。
