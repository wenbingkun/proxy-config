# Loon（iPhone / iPad，主力）

> 返回 [总览](../README.md)。下文仓库命令均在仓库根目录执行。

Loon 是 iPhone、iPad 的主力客户端（2026-10-24 起为主力；QX 已于 2026-12-24 冻结、Surge 已于 2026-10-24 冻结，若设备上留有多个代理 App 不要同时开启 VPN）。它采用**本地 bootstrap + 远程规则**：模板 `loon/bootstrap.example.conf` 进 Git，填好私密信息的 `loon/bootstrap.conf` 只留在本地。

## 第一次配置

1. 下载 `loon/bootstrap.example.conf`，重命名为 `bootstrap.conf`：

   ```
   https://raw.githubusercontent.com/wenbingkun/proxy-config/main/loon/bootstrap.example.conf
   ```

2. 本地填写：
   - `[Remote Proxy]`：去掉注释，填入真实机场订阅链接（单订阅架构，无需固定订阅名称）。机场要求用专用 DNS 解析节点时，在对应行追加 `server-dns="..."`（需 Loon 3.5.2 以上）。
   - `HOME_SSID`：全部换成家里 Wi-Fi 的名称，包括 `[Proxy Group]` 中的每个 ssid 组和 `[Host]` 中的 `ssid:HOME_SSID`。2.4G 与 5G 名称不同时，每个 ssid 组各追加一项 `"<SSID>" = DIRECT`，`[Host]` 追加 `ssid:<SSID> = server:system`。
   - `[MitM]`：在 Loon 中生成并安装、信任 CA，再把 `ca-p12` 和 `ca-passphrase` 填到本地文件。
3. 导入 Loon，模式保持「规则」，开启 MitM 和「MitM over HTTP/2」。

## 家庭 / 外出自动切换

这套配置不使用 `ssid-trigger`，在任何网络下都保持「规则」模式：

- **策略组层次**：策略页上方的 32 个基础组与路由器同名同集合（与已冻结的 QX 基础组同名同序，`🇺🇸 美国节点` 为 `select` 手动固定选择，其余地区组自动测速）；规则和插件实际引用的是排在最后的 16 个「· 自动」ssid 组（如 `🤖 人工智能 · 自动`、`🐟 兜底分流 · 自动`、`🇭🇰 香港节点 · 自动`）。连上家里 Wi-Fi 时走 `DIRECT` 交给路由器代理，外出则走同名基础组。
- **为什么放最后**：「· 自动」组里没有需要手动选的项，Loon 又不支持隐藏策略组，干脆统一垫底。
- **在家仍生效的能力**：规则层广告拦截（`🛡️ 安全防护`）、插件改写与 MitM 在家照常工作（路由器侧已不再拦广告）。DNS 目标是通过 `ssid:HOME_SSID = server:system` 交给路由器；它与按域名指定 DNS 的优先级官方文档未明说，实际以上游请求记录为准。

## 新设备验收（日常使用前）

1. SSID 切换：在家里 Wi-Fi 和蜂窝网络下分别访问一个会走代理的网站。请求记录中，「· 自动」组在家应为 DIRECT，在外应为同名基础组所选的节点。
2. 规则加载：`[Remote Rule]` 中每个列表的条数都不为 0，`geoip_cn.list` 应为 1 条。
3. GEOIP 命中：在蜂窝网络下访问 `http://114.114.114.114`（属于 CN，不在任何列表中）。请求记录应显示命中 `geoip_cn.list`，走 🇨🇳 国内服务。
4. 家里 DNS：查看请求或 DNS 记录，确认没有专门映射的域名由路由器（system）解析。

## 插件

哔哩哔哩使用 kokoryh 的插件（Sparkle，可莉插件库也分发同一作者的版本）。它要求 Loon 3.5.1 (992) 及以上，并需要在 Loon 的 MitM 设置里打开「MitM over HTTP/2」。

- **为什么换插件**：之前用的 Biliverse ADBlock v0.6.27 在新版详情页的播放器下方留下了一个广告卡片。我们怀疑它来自 `viewunite.v1.View/AIRelateAsync`：Biliverse 不处理这个接口，而这个插件会处理。2026-09-30 真机确认：换用这个插件后广告卡片消失，页面速度没有变慢。插件还会精简底栏和「我的」页。
- **跟随上游**：插件及其脚本跟随上游 master 更新，没有固定版本；试点测试时的版本是提交 `1bc5b545a544`。远程资源巡检只检查插件入口地址能否访问，插件内部加载的脚本和 jq 文件是否正常，要看 Loon 的日志。
- **全局影响**：插件会拦截 B 站的备用 API 域名（`app/api.biliapi.com`、`app/api.biliapi.net`）。它还会拦截目标端口 4480、4483、8082、9102，用来阻断 B 站 P2P。这条端口规则不限域名，**对所有 App 都生效**；如果某个 App 需要放行，只针对它的目标主机和端口单独放行，不要放开整个端口。
- **空降助手（需在设备上关闭）**：插件默认开启，请在 Loon 插件页手动关掉（参数存在 App 内部，`[Plugin]` 行改不了）。它会把视频 ID 发给第三方服务器 `bsbsb.top` 查询可跳过片段。
  - 上游 2026-10-30 提交 `0c3bc09b498e` 起，B 站 9.17.0 及以上改用备用方案：在播放请求（`PlayViewUnite`）等待查询完成（最多 3 秒），把命中片段的视频伪装成番剧来跳过，代价是不留播放历史、历史记录会被换成一部固定番剧且不支持杜比视界（见[上游说明](https://github.com/kokoryh/Sparkle/tree/master/src/script/bilibili#空降助手说明)）。
  - 关掉后空降助手入口（`bilibili.airborne`）不再运行，以上副作用都不会发生，评论优化和其余去广告照常。
- **默认开启的额外功能**：「优化评论区加载」会在请求阶段接管详情页和评论区的请求，可以在 Loon 的插件页关闭。
- **显示效果**：插件会把「我的」页显示为大会员样式，只改显示，不获得权益。

不要与其他 B 站改写（包括 Biliverse）同时启用。

插件图标只用小 PNG（对应 App 的 App Store 图标，几 KB），不用 GIF：上游的 560 KB 动图图标曾让插件页一直转圈，换图标后真机确认恢复。仓库托管插件的图标由 `scripts/build_loon_plugins.py` 统一设置，测试拒绝非 PNG。

当前其他插件以 `bootstrap.example.conf` 的入口和默认值为准；设备已验收的启用状态独立保留。

| 内容 | 当前实现 |
|---|---|
| 高德、YouTube、知乎 | 可莉原生插件；保留 Loon 自身更合适的实现，不与额外高德页面净化并用 |
| 微博、闲鱼、小红书 | 仓库冻结的 fmz200 来源；小红书共享仓库脚本 `xiaohongshu-channels-v2.js`，首页去视频笔记与视频、直播、短剧、热点频道 |
| 小红书开关 | 2026-10-24 起按功能分 6 个开关：搜索页、开屏广告、笔记详情小部件、去水印与保存、首页信息流、频道过滤，默认全开；域名拦截和 reject 改写不受开关控制。QX、Surge 没有插件参数，仍全部生效 |
| 闲鱼、大麦、网易邮箱、开屏补充开关 | 2026-10-24 起按 App 或功能分组：闲鱼 6 个、大麦 3 个、网易邮箱 3 个、开屏补充按 App 8 个，默认全开；闲鱼的 `iyes.youku.com` 域名拦截不受开关控制。说明见下 |
| 微信 | `WeChat.plugin`（2026-10-24）：外链解锁与公众号文章底部广告各一个开关，替代可莉微信外链与 `fmz200-WeChatOfficialAccount.plugin` |
| 网易邮箱、大麦、航旅、Safari | `NeteaseMail.plugin`、`DaMai.plugin`、`Umetrip.plugin`、`QSearch.plugin`；航旅共享可读二进制脚本，Safari 要求 DuckDuckGo |
| 小宇宙及其他 fmz200 按 App 补充 | 托管原生插件，小 PNG 图标；小宇宙保留 AI 总结、正常搜索、分类和推荐 |
| 阿里系 amdc | `AlibabaAmdc.plugin` 独立处理；闲鱼、大麦不再附带重复 amdc |
| 开屏补充 | `StartupSupplement.plugin`：神州、滴滴、一嗨、1688、拼多多、淘宝、得物；航旅 startup/discardrp 由航旅插件处理 |
| 微信读书、节点检测 | 固定来源的读书精简；可莉节点检测保留手动诊断，不提供旧定时通知 |

每个 App 只启用一个专用入口。专用插件与 blackmatrix7 合集可能重叠；Loon 同一阶段的匹配规则可全部执行，以真机日志核对效果。可莉资源巡检使用完整 iOS Loon UA，短 UA 曾返回 403。

微信插件说明：

- **外链解锁**：固定版本的 zZPiglet 脚本（与 QX、Surge 同一份）。被拦截的链接只会弹出通知，点击后用浏览器打开，所以必须在 iOS 设置里允许 Loon 通知；通知关闭时看起来就像没生效。微信不允许网页直接跳到其他 App，强制跳转会被再次拦截，所以不提供强制跳转开关。
- **公众号去广告**：只处理文章底部广告（`getappmsgad`，仓库脚本 `wechat-mp.js`）。商品推广（`cps_product_info`）由 blackmatrix7 去广告拦截，不受这个开关控制。
- MitM 主机不能用开关控制：两个开关都关掉后，相关域名仍会解密，只是不再处理。
- QX 没有插件参数，仍用分开的 `WeChatUnblock.conf` 与 fmz200 公众号 snippet；Surge 的 `wechat`、`wechat-mp` 模块不变。`fmz200-WeChatOfficialAccount.plugin` 继续生成发布，供回滚使用。

活跃自托管插件的新版语法说明（2026-12-29）：

- 全部 11 份活跃仓库插件（`StartupSupplement`、`DaMai`、`NeteaseMail`、`XianYu`、`Xiaohongshu`、`WeChat`、`Weibo`、`AlibabaAmdc`、`QSearch`、`Umetrip`、`WeRead`）均已统一迁至 Loon 3.5.1 (983)+ 新版语法（`#!loon_version = 3.5.1(983)`、`[Argument]` `switch,true,type=boolean`、`[Rewrite]` `request|response if … then …`、`[Script]` `response if … then script("…") with …`）。插件文件即维护真值，后续直接编辑新语法行；`fmz200-*` 保持上游原样镜像（仅换小 PNG 图标及小宇宙功能保留收窄），历史兼容回滚插件保持冻结不动。
- `Weibo.plugin` 原先 3 条普通 `REJECT` / `reject` 改写（`sdkapp.uve.weibo.com` 的 `get-lbs-cell-info.php|sdkconfig.php`、`logservice/service?`、`push/info?`）已按 Loon 3.5.1+ 新版语法转为 `reject(404)`（因新版 `[Rewrite]` 无无状态码断连动作，行为由直接断连变为返回 HTTP 404 空响应体）。
- 开关只停用**本插件**的处理。blackmatrix7 去广告也会拦截其中一部分请求：开屏补充的阿里系广告服务、拼多多、得物全部重叠，滴滴部分重叠；大麦「开屏与弹窗」、网易邮箱「广告」部分重叠。这些开关的说明里已注明，关掉后页面可能没有变化，排查时要同时看 bm7。
- MitM 主机不受开关控制，开关全关时相关域名仍会解密。QX、Surge 没有插件参数，仍全部生效。

**插件顺序**（2026-10-25 起）：**专用插件 → 开屏补充 → blackmatrix7 去广告**（`tests/test_loon_config.py` 守卫最后两项）。

- bm7 只在请求阶段做拒绝，普通 `reject` 会直接断连，一旦在请求阶段被拦，后面的处理就不会再跑。
- Loon 文档写明了脚本按配置顺序取第一条命中，但没写明插件间 HTTP Rewrite 的先后；按配置顺序推断，bm7 垫底时同一请求会交由专用插件自己处理（空 200、`{}` 或脚本），开屏补充紧挨在 bm7 前也能保住自己的 `reject(200)`。关闭的插件不参与匹配，位置无影响。

如果小红书频道或视频流又冒出来，先在 Loon 里点一次「更新全部插件」，再确认小红书插件里的「首页信息流」「频道过滤」开关仍开着（2026-10-24 复现过一次，脚本本身没问题，刷新插件后即恢复，当时未查明根因）。

旧转换插件、高德页面净化、豆瓣网页和神机重定向保留路径仅作兼容回滚，当前模板默认不加载（神机重定向的 Google 跳转已由安全重定向覆盖）；切勿新旧插件同时启用。

## 后续更新

`[Remote Rule]` 引用 `loon/rules/*.list`（由 `build_rules.py` 生成）和手工维护的 `loon/rules/geoip_cn.list`。`GEOIP,CN` 必须放在远程列表最后、不能写进本地 `[Rule]`——因为 Loon 本地规则优先于订阅规则，放本地会抢在 Privacy 等列表的国内 IP 规则之前命中。

规则内容随 Loon 资源刷新自动更新；策略组和资源行的变动则需要同步到本地 `bootstrap.conf`，同步边界见 [共享规则源](../rules/README.md#日常维护)。

已知效果差异、微信小程序开屏残留及一嗨素材限制见 [QX 说明](../quantumultx/README.md#兼容与已知限制)。模板里默认关闭的补充项按设备验收后再启用，别把通用去广告的域名覆盖等同于开屏已去干净。

航旅插件使用 `umetrip-safe.js`：无改动直接透传；有清理需求但含不安全整数时保留原响应并记录原因（可能保留广告）；原 `umetrip.js` 保留供回滚。
