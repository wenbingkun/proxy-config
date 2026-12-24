# 共享规则源

> 返回 [总览](../README.md)。下文仓库命令均在仓库根目录执行。

`rules/` 是仓库自维护规则的唯一编辑入口，由 `scripts/build_rules.py` 生成四端格式（同目录里的 `upstreams.yaml` 和 `mutable_container_baselines.yaml` 分别是上游治理元数据和可变 MitM 容器漂移基线，不会被当作规则源解析）：

| 产物 | 客户端 |
|---|---|
| `loon/rules/*.list` | Loon（主力，`[Remote Rule]`，`geoip_cn.list` 为手工维护） |
| `mihomo/rules/*.yaml` | ShellCrash（主力）、Clash Verge Rev（已冻结，rule-provider） |
| `quantumultx/filter/repo.snippet` | Quantumult X（已冻结，`[filter_remote]`，由生成链保活） |
| `surge/rules/*.list` | Surge（模块已冻结，托管配置中的 `RULE-SET`）；`reject_allow.list` 由 `hk_banks.yaml` 与 `intl_brokers.yaml` 生成，是拒绝列表的排除清单 |

## 日常维护

日常维护按以下步骤在仓库根目录执行：

```bash
# 1. 编辑规则文件（见下节"添加自定义规则"）
vim rules/ai_extra.yaml

# 2. 重新生成客户端专用文件
python3 scripts/build_rules.py

# 3. 如涉及策略或主配置变动，同步生成 ShellCrash 路由器公开策略模板
python3 scripts/build_router_config.py

# 4. 提交前全量检查（任一失败即停；离线迭代可用 --offline，提交前仍须跑无参数全量）
sh scripts/check_all.sh

# 可选：轻量巡检外部规则、脚本和图标，不会保存下载内容
python3 scripts/check_remote_resources.py --mode light
```

检查通过后，遵循 [AGENTS.md](../AGENTS.md#工作流程) 完成独立审核、在功能分支按 Conventional Commits 提交（避免直接 `git add .` 误带未跟踪文件），经 PR 授权合入 `main`。合入后：

| 客户端 | 同步方式 | 生效时间 |
|---|---|---|
| Loon（主力） | 自动拉取 `loon/rules/*.list` | 按 Loon 的资源刷新生效；也可在 App 中手动更新 |
| ShellCrash / Mihomo（主力） | 自动拉取 `mihomo/rules/*.yaml`；路由器本地部署任务拉取并注入 `config-router.template.yaml` | 规则按 provider 刷新（示例间隔 24h）生效；策略模板按本地任务计划或手动运行部署脚本生效 |
| Quantumult X（已冻结） | 生成链继续产出 `quantumultx/filter/repo.snippet` | 不再日常同步设备；恢复使用时按刷新生效 |
| Clash Verge Rev（已冻结） | 与 ShellCrash 共用 `mihomo/rules/*.yaml` | 不再日常同步设备 |
| Surge（模块已冻结） | 生成链继续产出 `surge/rules/*.list` | 不再日常同步设备；恢复使用时按外部资源刷新生效 |

**主配置与远程资源内容的同步边界**

上表说的是“已经配置好的远程资源或部署任务”如何更新，并不代表推了任意文件，设备就会自动跟上。主力端（Loon 与 ShellCrash）需分清下面几类改动：

| 改动类型 | Loon（iPhone / iPad，主力） | ShellCrash（路由器，主力） |
|---|---|---|
| 已引用的远程规则内容 | 对应 `[Remote Rule]` 成功刷新后加载；引用的策略组须已存在 | 对应 rule-provider 成功刷新后加载 |
| 策略组名称、候选、类型和测速参数 | 更新本地 `bootstrap.conf` 的 `[Proxy Group]` | 由已配置的部署任务成功应用策略模板；否则手动执行部署流程 |
| 增删资源引用、调整主配置中的规则映射 | 更新 `[Remote Rule]` / `[Plugin]` 资源行与策略引用 | 同上，仅限策略模板管理的部分 |
| 其他本地主配置 | `[General]`、`[Host]`、`[MitM]` 等条目需按修改内容手动同步；已有远程内容仍按各自机制更新 | ShellCrash 本地 DNS、TUN、sniffer、任务及覆写设置按各自部署说明处理，不由策略模板统一覆盖 |

手动同步时只改需要动的那几行，留好 Loon 的订阅、MitM 私密材料、家庭 SSID 和其他本地设置。设备已保存的策略组选择不保证随候选顺序变化而重置；如果原来选中的候选被删掉了，要确认一下客户端实际回退到了哪一项。Quantumult X、Clash Verge Rev 与 Surge 已冻结，不再要求日常同步设备本地主配置。

**远程资源巡检**

GitHub Actions 每周会自动以 `full` 模式跑一次巡检，手动触发 `Remote Resources` workflow 时可选 `light` 或 `full`：

- **覆盖范围与边界**：覆盖各端实际依赖以及仓库托管的重写/插件容器（包含保留用于兼容回滚的历史文件）；采用有限并发与超时，不 clone 上游仓库，也不把响应写进 Git。
- **`light` 模式**：只读每项前 4 KiB，快速抓出 404、HTML 错误页和错误的图标类型。
- **`full` 模式**：额外下载完整规则正文，校验 Clash YAML / Surge 语法、Mihomo provider 的 IP 覆盖漂移，以及固定脚本的上游字节变化。
- **日志脱敏**：失败日志会自动隐藏 URL 查询参数，避免把可能存在的 token 漏出去。

## 添加自定义规则

所有规则统一维护在 `rules/` 目录。

### 第 1 步：编辑或新建规则文件

规则文件为 YAML 格式，支持以下规则类型：

```yaml
# rules/my_service.yaml

domain_suffix:         # 匹配域名后缀（最常用）
  - example.com
  - api.example.com

domain:                # 精确匹配域名
  - exact.example.com

domain_keyword:        # 域名关键词匹配
  - example

domain_regex:          # 域名正则匹配
  - "^example\\..*"

ip_cidr:               # IPv4 CIDR
  - 1.2.3.0/24

ip_cidr6:              # IPv6 CIDR
  - 2001:db8::/32
```

### 第 2 步：在清单文件中注册

编辑 `rules/local_rules.yaml`，添加新规则集的映射：

```yaml
rule_sets:
  # ... 已有条目 ...

  - id: my_service          # 唯一 ID，用于生成文件名
    title: 我的服务规则       # 可读标题，用于注释
    source: my_service.yaml  # 对应的规则源文件名
    clash_policy: 🚀 手动切换 # Clash 代理策略组名称
    qx_policy: 🚀 手动切换   # Quantumult X 策略名称
```

> `clash_policy` 和 `qx_policy` 的值必须与你的客户端配置中的策略组名称完全一致。

### 第 3 步：生成、检查并按流程合入

```bash
python3 scripts/build_rules.py
sh scripts/check_all.sh
```

通过检查后，按 [AGENTS.md](../AGENTS.md#工作流程) 完成独立审核与功能分支 PR 合入 `main`（新增规则集还需按下方说明补齐各端引用行）。

脚本会自动生成：
- `mihomo/rules/my_service.yaml` — Clash rule-provider 格式
- `quantumultx/filter/repo.snippet` — QX filter 格式（整个文件重新生成）
- `loon/rules/my_service.list` — Loon 规则列表，不含策略；还需在 `loon/bootstrap.example.conf` 的 `[Remote Rule]` 中加一行，`policy=` 与 `qx_policy` 相同
- `surge/rules/my_service.list` — Surge 规则列表；还需在 `surge/proxy-config.conf` 的 `[Rule]` 中按清单顺序加一行 `RULE-SET,<URL>,<qx_policy>`（`tests/test_surge_config.py` 会校验）

Loon 与 Surge 都不支持 `domain_regex`，规则源里出现该类型时，生成器会直接报错。
