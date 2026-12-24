# Clash Verge Rev / Mihomo（Windows，已冻结）

> 返回 [总览](../../README.md)。下文仓库命令均在仓库根目录执行。

> **2026-12-24 起冻结**：Windows 桌面代理现已完全由路由器 ShellCrash 接管，本机 Clash Verge Rev 客户端已停用并冻结。仓库不再进行 Windows Verge 设备同步、客户端开关调优、Windows 进程规则演进或真机验收。
> **注意**：`mihomo/verge/config.yaml` 目前仍作为 ShellCrash 路由器模板（`mihomo/shellcrash/config-router.template.yaml`）的唯一上游生成源继续维护（见 [build_router_config.py](../../scripts/build_router_config.py)），以保持路径稳定与生成链兼容；后续对该文件的调整仅面向路由器策略与规则需求。日后若在 Windows 重新启用 Verge，请重新核对客户端开关并重做真机验收，不要沿用历史结论。详见 [AGENTS.md](../../AGENTS.md)。

本目录的 `config.yaml` 同时是路由器模板的唯一来源，见 [ShellCrash 接入](../shellcrash/README.md)；规则集在 [`mihomo/rules/`](../rules/)，由共享规则源生成。

Clash 采用 **rule-providers** 架构，规则文件托管在 GitHub，客户端定期自动拉取。

## 第一次配置（仅需一次）

### 第 1 步：下载主配置文件

下载 `mihomo/verge/config.yaml`（单订阅配置，只包含 `Sub`）。

### 第 2 步：填写机场订阅链接

打开下载的文件，找到 `proxy-providers` 部分，将 `Sub.url` 占位符替换为你的真实订阅：

```yaml
proxy-providers:
  Sub:
    url: "https://your-subscription-url.com/subscription.yaml?token=your-token"
```

> 此文件保存在本地，不要将真实订阅链接提交到 Git。

### 第 3 步：在 Clash Verge Rev 中导入本地配置

进入左侧「订阅」页面，点「新建」选择填好的 YAML 文件，或直接把文件拖进去，再选中新增的配置卡片。Clash Verge Rev 会把文件复制进自己的 `profiles` 目录，之后移动或删掉原文件都不会影响已导入的副本；以后要换订阅 URL，直接编辑 Verge 里的配置副本或重新导入即可。菜单行为以 [Clash Verge Rev 官方“本地配置”说明](https://www.clashverge.dev/guide/profile.html#本地配置) 为准。

> **`🇺🇸 美国节点` 手动固定选择与健康检查约定**：`🇺🇸 美国节点` 为 `select`（`proxies: [REJECT]`、`use: [Sub]`，保持 32 基础组 + 显式 `GLOBAL` 组），可在面板中手动固定到实测最稳的美区节点；静态首位 `REJECT` 确保订阅为空或过滤无命中时严格拒绝，而非静默回退 `COMPATIBLE` / 直连。**首次导入或从旧版 `fallback` / 双订阅迁移后，务必在面板中检查并手动选定目标美区节点**（避免停留在首位 `REJECT`）。`Sub` 在 provider 级设 `health-check: { enable: false, timeout: 3000 }`，其余自动测速/故障转移组由 `lazy: true` 按 `https://www.gstatic.com/generate_204`、`interval: 180`、`timeout: 3000`、`tolerance: 80` 按需探测。历史 `mihomo/verge/config-single.yaml` 已合并为 `mihomo/verge/config.yaml`；升级本地配置副本前先备份现有 YAML，保留本地 `Sub.url`（及本地覆写字段）即可，回滚时直接切回备份副本。

### 第 4 步：设置 Clash Verge Rev 开关

主配置是运行参数的唯一来源，Verge 中可能覆写配置的开关建议如下：

| 开关 | 建议 | 原因 |
|---|---:|---|
| 系统代理 | 开启 | 让遵循系统代理的 Windows 应用进入 Mihomo |
| 开机自启、静默启动 | 按需开启 | 不改变分流语义 |
| 虚拟网卡 / TUN | 关闭 | 当前配置明确使用系统代理，不启用 TUN |
| 局域网连接 | 关闭 | 配置使用 `allow-lan: false`，避免向局域网暴露代理端口 |
| DNS 覆写 | 关闭 | 保留 YAML 中的 fake-ip、上游 DNS 和分流设置 |
| IPv6 | 开启 | 配置使用 `ipv6: true` 和 `dns.ipv6: true`，与已开启 IPv6 的家庭网络和路由器保持一致 |
| 统一延迟 | 开启 | 与配置的 `unified-delay: true` 保持一致 |

别用 Verge 开关把上面这些值反向盖掉。控制器只监听 `127.0.0.1:9090`，没有额外鉴权时不要改成局域网地址。如果你用 WSL2 镜像网络，直接走 Windows 回环代理（如 `http://127.0.0.1:7897`）就行，不用开「局域网连接」；用其他 WSL 网络模式时，先确认宿主机可达地址与防火墙边界再决定是否单独开放。

## 后续更新（已引用规则内容自动刷新）

`config.yaml` 中所有自维护的规则集都通过 `rule-providers` 引用 jsDelivr `@main` 地址：

```yaml
rule-providers:
  AIExtra:
    type: http
    behavior: classical
    format: yaml
    url: "https://cdn.jsdelivr.net/gh/wenbingkun/proxy-config@main/mihomo/rules/ai_extra.yaml"
    interval: 86400
    # ...
```

修改 `rules/` 下的规则后，按[日常维护](../../rules/README.md#日常维护)生成 `mihomo/rules/*.yaml` 并合入 `main`，Clash 会在后续按配置刷新（示例间隔 24 小时）成功加载时取得新规则集；也可在面板中手动触发 Provider 刷新。这只更新已引用规则集的内容；Verge 中配置副本的策略组、`rule-providers` 与 `rules` 定义不会随之改变，见[日常维护](../../rules/README.md#日常维护)末尾的同步边界说明。

## Mihomo 规则取舍（Windows 与路由器共用）

- **基础规则与命名**：第三方规则按实际语义命名和使用。Loyalsoldier 的 `private.txt` 其实是私有网络域名清单（不是隐私或广告拦截），所以配置里叫 `PrivateDomain` 并优先直连；它的 `*.txt` 内容包含 YAML `payload`，因此 provider 使用 `format: yaml`。恶意域名由 URLhaus 域名列表提供，交给 `🛡️ 安全防护` 处理。
- **AI 分流**：使用 MetaCubeX 的 OpenAI、Anthropic、GitHub Copilot、Google Gemini 独立域名集，再由仓库 `AIExtra` 补齐其他服务（如 JetBrains AI / Grazie、沉浸式翻译），避免把整个支付、CDN 或通用云域名都拖进 AI 策略。
- **游戏与社区分流**：
  - Windows 和路由器上的 Steam、Epic、PlayStation、Xbox、Nintendo、Battle.net 统一由 `Game` 聚合规则送进 `🎮 游戏平台`，不再重复加载覆盖不全的 Steam 独立 provider；已核验的 Steam 下载 CDN（`SteamDownload`）与 Steam CM / 登录认证域名（`SteamDirect`）共同排在三条 Steam 进程规则之前直接 `DIRECT`（下载走直连并降低共享代理出口触发登录/扫码 `Rate Limit Exceeded (84)` 的风险），商店、社区、创意工坊和静态资产（含 `steamcdn-a.akamaihd.net`）留在 `🎮 游戏平台`。
  - Just Dance 新版主机服务（`just-dance.com`）与 Just Dance Now（`justdancenow.com`）由 `GameExtra` 补齐，Ubisoft 登录、`cdn.ubi.com` 内容及 Nintendo 平台域名继续由 `Game` 接管。（QX 没用这个 Clash 聚合 provider，仍保留各平台独立远程规则，通过生成的本地补充规则覆盖 Just Dance。）
  - V2EX（含 `v2ex.co`、`v2ex.pro` 静态资源）与 Linux.do（含 `ldstatic.com` 静态资源）归入 `👨‍💻 开发服务`；Imgur（`imgur.com`、`imgur.io`、`imgurinc.com`）与 `redditspace.com` 归入 `🌐 社交平台`。
- **DAZN / Cloudflare / Amazon 只用纯域名**：不加载第三方 IP 段，既能按服务域名正常分流，也能避免 Akamai、CloudFront、Cloudflare 等共享 CDN IP 把 JetBrains AI、RevenueCat、Sentry、Intercom、Let's Encrypt CRL、Bing 等无关请求误判成流媒体、电商或开发服务；未命中的共享基础设施请求交给后续通用规则兜底。纯域名版使用独立缓存文件名，升级不会误用原来的 classical 缓存。
- **弃用 GlobalMedia 聚合 provider**：路由器实测监看显示，GlobalMedia 命中的几乎全是误归类（Cloudflare Challenge、微软 Akamai 图片 CDN 等）以及 `+.cloudfront.net`、`+.akamaized.net`、`+.llnwd.net` 这类过宽的 CDN 通配，而 Netflix、Disney+、YouTube、HBO、Hulu、Prime Video、巴哈姆特、DAZN 等常用媒体都有独立 provider。移除后，Cloudflare Challenge 由 Cloudflare 规则归入 `👨‍💻 开发服务`，微软 CDN 归 Microsoft 规则接管，仓库的 `MicrosoftExtra` 同时固定覆盖实测微软 Akamai 图片域名并补上上游缺失的 `msftstatic.com`。没有独立规则的冷门媒体落入通用代理而非 `🎬 流媒体`，这是有意取舍。

跨端一致的策略约定（Apple 服务、IPv6 / UDP、地区组、Steam）见 [设计说明](../../docs/design.md#跨端策略约定)。

## 去广告能力边界

Mihomo 与 ShellCrash 的广告域名规则能在 DNS / 域名层拦住已知广告和追踪请求，但替代不了 Quantumult X 的 HTTPS MitM、rewrite 和脚本，也做不了网页元素隐藏这类内容层清理。Windows 建议配合浏览器内容拦截扩展一起用，别把路由器规则等同于 QX 的完整去广告能力。

## 关于 Clash 主配置远程更新

公共 `config.yaml` 里放的是订阅占位符，没有本地覆写或私密注入的话，不能直接当完整远程订阅来跑：

```
https://raw.githubusercontent.com/wenbingkun/proxy-config/main/mihomo/verge/config.yaml
```

Windows 目前仍采用「主配置留本地 + rule-provider 自动刷新」的方式。千万别直接开启公共主配置自动覆盖，否则本地订阅 URL 会被占位符冲掉。
