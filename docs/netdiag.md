# iPhone 网络诊断（netdiag）

让具备本机读取权限的 WSL 代理直接读取 iPhone 的网络行为，用户只需复现问题。脚本是 `scripts/netdiag.py`（只用标准库），记录存放在 `~/.local/state/ios-netdiag`，保留 7 天，不进仓库。

## 数据来源与能力边界

| 来源 | 内容 | 条件 |
|---|---|---|
| 路由器 Mihomo `/logs` 流 | iPhone 进入 Mihomo 内核的每条新连接：源端口、主机、命中规则、策略链；拨号失败等告警 | iPhone 在家庭 Wi-Fi；QX / Loon / Surge 在家都把流量交给路由器。ShellCrash 让国内域名和 IP 绕过内核，**国内流量（如 B 站、微信）看不到**（2026-10-04 实测）。只按 `DEVICE_IPS` 过滤时，iPhone 经临时 IPv6 地址发出的连接看不到；配置下文的 IPv6 归属后可以看到 |
| 路由器 `/connections` | 采集时仍打开的连接：远端 IP、DNS 模式、流量 | 同上 |
| Loon MCP（**当前主力**，Loon 3.5.5+） | 按需只读查询（不做后台轮询）：VPN 运行态/内存/规则统计、DNS 状态与 `ssidServers`、隧道日志尾部（最新 16 KiB）内 `[Error]`/`[Warn]`、纯本地规则预匹配（`loon_rule_match`，禁 `resolve=true`）；手机侧开启「保留请求记录」时额外拉取时间窗内请求统计、Top 域名/策略、失败与 REJECT 汇总（覆盖国内流量与 App 内规则/改写命中） | iPhone 在家庭局域网，Loon 开启本地 HTTP MCP 服务；建议关闭脚本管理、抓包访问与 MitM 管理等敏感权限，仅保留只读诊断所需权限 |
| Surge HTTP API（**当前未使用**：Surge 2026-10-24 起冻结） | 每个请求的规则、策略、notes（DNS、规则评估、错误）、耗时，以及 DNS 缓存、事件、模块；`/v1/requests/recent` 只保留最近 50 条，记录器每 2 秒轮询 | Surge 是当前 VPN，启用本地模块 `netdiag-api.sgmodule`；iPhone 在家庭局域网，或用数据线连电脑（蜂窝网络也可） |

Loon 3.5.5 起提供本地 HTTP MCP 服务，已纳入 `scripts/netdiag.py` 与路由器视角互补：在家时，手机侧的国内流量、规则层 REJECT、改写/脚本命中与隧道报错由 Loon MCP 读取，进入路由器内核的境外分流、节点拨号与 IPv6 链路继续由路由器 Mihomo 侧记录。`scripts/netdiag.py` 对 Loon MCP 采用**按需实时查询（不常驻轮询）+ 硬编码只读工具白名单 + 拒绝 HTTP 重定向**，明确拒绝任何写操作、主动测速/发网探测（含 `loon_benchmark_*`、`loon_dns_query`、`loon_script_run` 及 `resolve=true`）以及敏感明文读取（如 `loon_profile_get`、`loon_policy_get`、抓包 Body、`loon_request_get`）。蜂窝网络和外部 Wi-Fi 下 Loon MCP 不可直连，需要回到家庭局域网读取历史日志或留存请求记录。QX（2026-12-24 起冻结）无外部诊断接口。

历史备选方案（Loon 3.5.5 之前用过的**临时局域网诊断插件**，2026-10-24 材料在 `.local/loon/2026-10-24-xhs-weixin-splash/diag/`，不进仓库）仅在需无 MCP 时捕获特定接口请求/响应摘要时参考，日常排查已由 Loon MCP 替代。

本次采集未获得可用于逐请求网络诊断的 iOS 系统日志（2026-10-04，iOS 27.2，`pymobiledevice3 syslog live`，默认日志级别）：Surge、Loon、QX 三个隧道进程（Surge-iOS-NE、LoonTunnelProvider、Quantumult X Tunnel）的采集结果中只见系统框架日志，域名显示为 `<private>`，没有 App 自己的逐请求记录；Loon 主 App 自己的日志同样被隐去。这一结论只针对这条采集路线，不推广到其他版本、日志级别或采集方法。

iOS 同一时间只能运行一个 VPN，对比三端行为时需要依次切换 App 复现。

## 安装（本机一次）

1. `~/.config/ios-netdiag/env`（权限 600）：

   ```sh
   ROUTER_API=http://<路由器 IP>:9999
   ROUTER_SECRET=<路由器控制器密钥>
   DEVICE_IPS=<iPhone 局域网 IP>
   # Loon MCP 只读诊断（主力，Loon 3.5.5+）
   LOON_MCP_URL=http://<iPhone 局域网 IP>:9270/mcp
   LOON_MCP_TOKEN=<Loon-MCP-令牌>
   # 以下两行在启用 Surge 模块后再加（Surge 已冻结）；值后面不能写注释
   SURGE_API=http://<iPhone 局域网 IP>:6171
   SURGE_KEY=<模块里的密钥>
   ```

2. `python3 scripts/netdiag.py install-service`：安装并启动 systemd 用户服务 `ios-netdiag.service`，持续记录。服务直接运行当前工作区里的 `scripts/netdiag.py`：切到没有这个文件的分支前，先 `systemctl --user stop ios-netdiag ios-netdiag-usb`，切回后再 `start`；卸载时 `systemctl --user disable --now` 这两个服务，并删除 `~/.config/systemd/user/ios-netdiag*.service`。
3. 数据线路径（可选，蜂窝网络下读取 Surge）：Windows 装“Apple 设备”App，iPhone 用数据线连接并信任；WSL 建 venv 装 `pymobiledevice3`，在 env 中加 `PYMOBILEDEVICE3=<venv>/bin/pymobiledevice3` 与 `SURGE_API_USB=http://127.0.0.1:16171`，再运行一次 `install-service`，会多装 `ios-netdiag-usb.service`（经 Windows usbmuxd `127.0.0.1:27015` 把本地 16171 转发到 iPhone 的 6171）。局域网不通时记录器自动改走 USB。Windows 重启后需要先打开一次“Apple 设备”App，usbmuxd 才会运行。
4. Surge（可选）：把 `surge/netdiag-api.example.sgmodule` 复制为 iCloud Drive/Surge/`netdiag-api.sgmodule`，换成随机密钥，在 Surge 的模块列表中启用。该 API 监听所有网卡，在不信任的 Wi-Fi 上可以关掉模块。
5. IPv6 归属（可选）：iPhone 也会用临时 IPv6 地址连到路由器，这些地址没法写进 `DEVICE_IPS`。在 env 中加：

   ```
   ROUTER_SSH=<已配好免密登录的 ssh 主机别名>
   DEVICE_MACS=<与 DEVICE_IPS 同顺序的 MAC>
   # ROUTER_LAN_IF=br-lan（默认值）
   ```

   然后重启服务。iPhone 的“设置 → 无线局域网 → 家庭 Wi-Fi ⓘ → 私有无线局域网地址”必须是“固定”，`DEVICE_MACS` 就填那里显示的地址。两项要么都填、要么都不填；格式错误、条数与 `DEVICE_IPS` 不等或有重复时，记录器报配置错误，IPv4 照常记录。

## 使用

```sh
python3 scripts/netdiag.py status              # 服务、路由器、Loon MCP、Surge、iPhone 是否可达
python3 scripts/netdiag.py collect --since 15m # 生成会话目录并打印 Markdown 报告
python3 scripts/netdiag.py get loon loon_dns_status
python3 scripts/netdiag.py get loon loon_rule_match --tool-args '{"host":"openai.com"}'
python3 scripts/netdiag.py get router /proxies
python3 scripts/netdiag.py get surge /v1/dns   # 仅 Surge 启用时使用（已冻结）
```

报告包含：数据来源状态、问题列表（Loon 窗口内日志尾部 `[Error]`/`[Warn]` 与失败请求、路由器告警和 REJECT、Surge 问题）、Loon 运行态/DNS/窗口域名与拦截汇总、路由器连接按主机汇总、两边共同观测到的域名。原始数据在会话目录的 JSON 文件中（Loon 采集载荷与错误文本在落盘前会做 SSID/密钥脱敏）。当 Loon 手机侧未开启「保留请求记录」时，`collect` 仍会输出运行态、DNS、规则数与日志尾部告警，并在 `Sources` 中标明 `retention=off`；日志仅读最新 16 KiB，日志较大时 `Sources` 会显式提示可能未覆盖整个窗口。

## 给代理的约定

报告的 Sources 段标有 `INCOMPLETE` 时，表示有实时数据没拿到，报告只覆盖已记录的部分；`ids skipped` 表示 2 秒轮询可能漏掉了请求，计数只是下限。

IPv6 归属的工作方式和边界：
- 记录器每 30 秒（遇到未知 IPv6 源时最快 10 秒）经 SSH 读一次路由器的 DHCP 租约和 `ip -6 neigh show dev <LAN_IF>`。只有租约 MAC 等于 `DEVICE_MACS` 时，才把邻居表里属于这个 MAC、状态正常的公网 / ULA 地址算作该设备的地址；链路本地地址不在范围内。
- 每条 IPv6 记录带 `v6`：`current` 表示本次记录器会话里最近一次读取成功，且距今不超过 90 秒；`grace` 表示读取失败、记录器刚启动尚未读取成功，或该地址已不在最近一次成功读取里，但距离最后一次看到它不超过 10 分钟。超过 10 分钟就不再归属。
- 租约 MAC 变了、找不到租约、或者同一地址同时对应其他 MAC 时，立即停止归属；冲突的地址要连续两次成功读取都只对应目标 MAC 才恢复，冲突记录保留 7 天。
- 状态快照在 `STATE/v6map.json`（只由记录器写），每次读取的事件在 `records/<日期>/v6map.jsonl`。`collect` 会按事件列出窗口内读取失败、身份异常或没有刷新记录的区间（`INCOMPLETE: IPv6 attribution …`），并按快照过滤 `/connections`。快照分两种情况：读取失败或陈旧但结构完好时仍按上面的宽限规则使用，同时标 `INCOMPLETE`；快照不存在、无法解析、结构或字段无效，或者是用另一套配置（`ROUTER_SSH`、`DEVICE_MACS`、`ROUTER_LAN_IF`、`DEVICE_IPS`）生成的，就完全不用，退回只按 IPv4，直到记录器按当前配置刷新。
- 每次读取都要求租约和邻居表两段完整（远端命令每一步都必须成功，两段各有结束标记，行格式必须可识别）；截断或格式异常算读取失败，不会当成空表。
- 不暂存内容：地址第一次出现、到下一次读取之前的连接不会被记录。`missed_before_attribution`、`unknown_dropped`、`overflow` 是这类丢弃的计数，只是下限；为 0 也不能证明没有漏记。
- 未配置时，Sources 写 `IPv6: not attributed (IPv4/explicit DEVICE_IPS only)`。

用户说“分析刚才的网络行为”时：先 `status`，再按用户描述的时间 `collect --since <窗口>`，读报告和会话目录里的原始 JSON 定位问题，必要时用 `get router ...` 或 `get loon <只读工具>` 查询当前策略选择、DNS 或零发网规则预匹配。日常只需围绕主力 Loon（MCP）+ 路由器采集（QX 与 Surge 已冻结）；如需在 Loon 侧看到逐请求统计，先请用户在手机上临时开启「保留请求记录」，排查完再关闭。报告和原始数据含浏览记录，只在回复中引用必要部分，不提交、不上传。报告只自动隐去家庭 SSID（含 Surge `SSID:` 与 Loon 日志 `Net Environment:`）：原始 JSON 里仍可能有代理节点域名/IP、机场相关域名，回复、`.local` 以外的文件、提交说明和 PR 中都不能出现这些内容。


诊断 API 请求直接连接 LAN/USB 地址，不使用环境 HTTP 代理。Loon 的 `LOON_MCP_TOKEN`、Surge 的 `SURGE_KEY` 和配置了鉴权的路由器 `ROUTER_SECRET` 必须是至少 24 字符的随机 key，拒绝占位值及明显弱值；可用 `python3 -c 'import secrets; print(secrets.token_urlsafe(32))'` 在本机生成，然后在设备和本机配置中同步，勿提交或粘贴到公开报告。

`get` 与 Loon 采集路径会自动遮蔽 JSON 字符串中的 Surge `SSID:`、Loon 日志 `Net Environment:` 以及本机配置的 API key / token（不覆盖自由格式策略定义或其他任意字段，故白名单已排除 `loon_policy_get` / `loon_profile_get`）；这不是通用隐私清洗。请求记录、节点名、IP、浏览域名及采集报告仍属于私密材料，只放本机，不上传。采集线程退出会使服务失败，由 systemd 重启；普通网络断连仍由采集线程重试。
