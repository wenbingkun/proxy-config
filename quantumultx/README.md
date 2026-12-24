# Quantumult X（iPhone / iPad，已冻结）

> 返回 [总览](../README.md)。下文仓库命令均在仓库根目录执行。

> **2026-12-24 起冻结**：仓库今后仅积极维护 Loon 与 ShellCrash 两条主力线。Quantumult X 停止新增或更新专用重写/去广告适配、模板演进、设备同步与真机验收；规则层 `quantumultx/filter/repo.snippet` 与现有校验测试仍随共享规则源由 `scripts/build_rules.py` 自动维持。
> 注意冻结的是 QX 专用适配，不是整个目录闭包：`quantumultx/scripts/` 下被 Loon 插件共用的托管脚本（如 `xiaohongshu-channels-v2.js`、`amdc.js`、`umetrip-safe.js`、`wechat-mp.js` 等）仍随 Loon 正常维护。日后恢复使用时，请按现行配置重做真机验收，不要沿用冻结前的结论。详见 [AGENTS.md](../AGENTS.md)。

Quantumult X 曾是 iPhone、iPad 的备用客户端（主力为 Loon，2026-10-24 起；QX 已于 2026-12-24 冻结）。它采用 **本地 bootstrap + 远程 snippet** 架构，保证 MitM 证书等本地私密信息永远不会被远程配置覆盖。

## 第一次配置（仅需一次）

**第 1 步：获取 bootstrap 模板**

将仓库中的 `quantumultx/bootstrap.example.conf` 下载到本机，重命名为 `bootstrap.conf`。

你可以通过以下方式获取文件内容：

```
https://raw.githubusercontent.com/wenbingkun/proxy-config/main/quantumultx/bootstrap.example.conf
```

**第 2 步：填写本地私密信息**

用文本编辑器打开 `bootstrap.conf`，找到以下位置并填写：

```ini
[server_remote]
# 将下面注释去掉，替换为你的真实机场订阅链接（单订阅架构，tag 可自由命名）
# https://your-subscription-url.com/api/v1/client/subscribe?token=your-token, tag=机场订阅, update-interval=86400, opt-parser=true, enabled=true

[mitm]
passphrase = # 在设备本地填写 MitM 密码短语
p12 = # 在设备本地填写 p12 证书（base64）
hostname =   需要解密的域名列表（如 *.example.com）
```

> MitM 信息可以从 Quantumult X 的"MitM"设置页面导出，或者生成新证书后复制过来。

接着把家庭 Wi-Fi 名称替换到以下两处（只留设备本地，不进仓库；日后新增或改名时两处同步改）：

- `[policy]` 末尾 16 行 `ssid=… · 自动, …, HOME_SSID:DIRECT` 中的 `HOME_SSID`（详见[家庭 / 外出自动切换](#家庭--外出自动切换)）；2.4G 与 5G 不同名时，每行末尾追加 `, <SSID>:DIRECT`。
- `[dns]` 全局 `doh-server` 行的 `excluded_ssids=HOME_SSID`；有多个家庭 SSID 时须填全全部名称，并逐个网络验证 DNS 切换。

**第 3 步：导入 Quantumult X**

在 Quantumult X 中，进入 **「配置文件」→「从文件导入」**，选择刚才编辑好的 `bootstrap.conf`。

导入完成后，bootstrap 中已预配置的远程资源（规则、重写、脚本等）会在 QX 首次刷新时自动拉取。

## 当前去广告入口

按效果选择各端实现，不要求三端来源一致。同一 App 只启用一个专用入口；阿里系 amdc 是独立的跨 App 调度处理。模板的 `enabled` 是新安装默认值，设备按已验收选择启用，不能据模板推断设备状态。

| 内容 | 当前 QX 入口 |
|---|---|
| 高德 | `rewrite/Amap.snippet`，墨鱼固定规则与仓库页面清理合并；含分流，在重写和分流各加载一次，均开启解析器 |
| 微博、闲鱼 | `rewrite/fmz200-Weibo.snippet`、`rewrite/fmz200-XianYu.snippet`；微博含分流，需两处加载；闲鱼只有重写，加载到分流会报空资源错误 |
| 网易邮箱、大麦、航旅纵横 | `rewrite/NeteaseMail.conf`、`rewrite/DaMai.conf`、`rewrite/Umetrip.conf` |
| Safari、YouTube、微信外链 | `rewrite/QSearch.conf`、`rewrite/YouTube.conf`、`rewrite/WeChatUnblock.conf` |
| 小红书、知乎、小宇宙 | 仓库 `rewrite/fmz200-*.snippet`；小宇宙保留 AI 总结、正常搜索和推荐，小红书首页去视频笔记与视频、直播、短剧、热点频道（`xiaohongshu-channels-v2.js`） |
| 阿里系 amdc | `rewrite/AlibabaAmdc.conf`，其他专用入口不再带 amdc |
| 共用开屏补充 | `rewrite/StartupSupplement.conf`：神州、滴滴、一嗨、1688、拼多多、淘宝、得物；航旅 startup/discardrp 归航旅入口 |
| 铁路 12306 | `rewrite/12306.snippet`（墨鱼 `12306.js` 的可读托管副本 `scripts/12306-ads.js`）：`ad.12306.cn` 直连后在本地回应广告位请求。在重写（带 `#regout=^host%2C&ntf=0`）和分流各加载一次；分流放在 `[filter_remote]` 第一项、不带 `force-policy`，才能排在 AdRules 的拒绝之前。代价是这个主机上的其他请求也不再被拒绝 |
| Reddit | `rewrite/fmz200-Reddit.snippet`：去掉推广帖并取消 NSFW 遮罩，不伪装 Premium。墨鱼版的脚本是混淆的，无法审核，所以不用 |

**`[rewrite_remote]` 顺序**（2026-10-25 起）：**专用重写 → 开屏补充 → blackmatrix7 去广告**（`tests/test_qx_config.py` 守卫最后两项）。

- bm7 全是请求阶段的拒绝，其中普通 `reject` 返回 404，短时间重复请求还会延迟 0–5 秒。QX 未写明跨资源的匹配顺序；按配置顺序推断，bm7 放在最后时同一地址会由专用重写自己处理（200、`{}`、1 像素图、echo 或脚本）。
- 少数专用规则本身写的是 `reject`（虎扑、中国移动各有几条），对应地址会从 bm7 的 200 变成 404。若 QX 实际是不分类型整体取首条命中，高德首页、消息等原被 bm7 拒绝的接口会转由专用脚本处理响应，以真机表现为准。

KOP 资源解析器及四个辅助脚本（IP_API、地理位置、节点信息、流媒体查询）均固定到原站完整提交，版本以模板为准。升级前重新核验字节与功能，辅助任务的时间和开关保持现有设置；注意固定脚本并不会冻结上游查询服务的响应。

脚本固定版本与来源记录在资源文件头和生成器里。fmz200 的混合资源含分流时，须在 `[rewrite_remote]`、`[filter_remote]` 各引用一次并开启 `opt-parser=true`；纯重写资源不加分流。微信公众号、美团外卖、虎扑、米家、猫眼、乐刻、豆瓣 App、中国移动均为按需启用的补充。

知乎重写 URL 上的 `#regout=^(USER-AGENT|IP6-CIDR)%2C&ntf=0` 用来排除会被解析为 `url reject` 策略的混合分流行（独立分流 URL 不加此参数）；请保留模板参数，以免冒出多余策略组。

Safari 超级搜索要求默认搜索引擎设为 DuckDuckGo；App Store 地区页面跳转不改变 Apple 账号地区，跨区下载仍须切账号或地区。

### 哔哩哔哩（仓库冻结版）

- **来源与修正**：使用仓库冻结的 `quantumultx/rewrite/bilibili_ad.conf`（deezertidal 转载的墨鱼 `biliad.conf`，最后更新 2023-06-08），原失效脚本 `bilibili_json.js` 已替换为 `quantumultx/scripts/bilibili_json-safe.js`（基于墨鱼删库前最后一版，2026-10-07 修正单次完成并做安全与健壮性修正；旧脚本保留供回滚）。上游均已停更，不要与墨鱼自建站 `BiliBiliAds.conf` 或 Biliverse ADBlock 同开。
- **MitM 取舍与已知限制**：该规则解密 `app.bilibili.com` 等接口主机，但有意不解密 `grpc.biliapi.net`——只要解密 `app.bilibili.com`，QX 下历史记录和评论区加载就可能偏慢。视频播放页下方的推广卡来自 `grpc.biliapi.net` 的 `bilibili.app.viewunite` 接口，冻结版处理不到（真机已确认）；QX 上接受这一限制：要去掉它，除了要解密 `grpc.biliapi.net`，还需另加处理该接口的规则，这会让加载再次变慢。
- **冻结边界与可选参数**：规则、`bilibili_json-safe.js` 以及两份外部脚本（app2smile `bilibili-proto.js`、yjqiang `bilibili_dynamic.js`，固定到 2026-09-30 提交）均不随上游变动。它自带 hostname，沿用 `opt-parser=true`，无需 `#outhn=*`，也不依赖「仓库自定义重写」。脚本把「我的」页改成大会员样式仅影响本地显示，不获得真实权益。
- **排除动态规则（未经真机验证）**：冻结版两条动态规则均含 `DynAll`（app2smile 那条还含 `app.bilibili.com` 旧接口 `view.v1.View/View`，当前播放页广告不走它）。若想排除，可将 bootstrap 中的链接改为 `https://raw.githubusercontent.com/wenbingkun/proxy-config/main/quantumultx/rewrite/bilibili_ad.conf#out=DynAll`（原链接无 `#` 参数，首个参数用 `#`，后续才用 `&`），会把 app2smile 那条整行去掉。

## 家庭 / 外出自动切换

与 Loon 相同（见 [Loon 说明](../loon/README.md#家庭--外出自动切换)）：不使用 `running_mode_trigger` 或 `ssid_suspended_list`，运行模式在任何网络下都保持「规则分流」。策略页上方的 32 个基础组与 Loon 同名同序、与路由器同名同集合（`🇺🇸 美国节点` 为 `static` 手动固定选择，其余地区组自动测速），在这些组里选择节点。规则实际引用的是排在最后的 16 个「· 自动」ssid 策略（如 `🤖 人工智能 · 自动`、`🐟 兜底分流 · 自动`、`🇭🇰 香港节点 · 自动`）：

- 连上家里 Wi-Fi：走 DIRECT，交给路由器上的 ShellCrash 分流；
- 其他 Wi-Fi 与蜂窝：走同名基础组，即原来在 QX 里选好的节点。

「· 自动」策略里没有需要选择的内容。`🛡️ 安全防护` 不包装，在家仍然 REJECT；重写、脚本和 MitM 在家同样生效。`[dns]` 中的全局 `doh-server` 带 `excluded_ssids=HOME_SSID`：在家跳过 DoH，查询退回普通 `server`，由路由器把 53 端口劫持给 Mihomo 解析（依赖 ShellCrash 当前的 DNS 劫持）；外出照常使用 DoH。分域名的 DNS 设置，以及本地添加的机场节点专用 DoH，都不受影响。

真机验收（同步配置后各做一次）：

1. 家里 Wi-Fi：打开一个会走代理的网站（如 Google），「请求记录」里应显示 `🐟 兜底分流 · 自动` 或对应服务的「· 自动」策略、出站为 DIRECT；网站仍能打开（由路由器代理）。
2. 蜂窝或其他 Wi-Fi：同一网站的出站应为同名基础组所选的节点。
3. 两种网络下各打开一个已知广告域名或 B 站首页：广告请求仍为 REJECT，B 站去广告仍生效。

## 后续更新（已引用规则内容自动刷新）

仓库中的规则文件（`quantumultx/filter/repo.snippet`）已在 bootstrap 中配置为远程资源：

```ini
[filter_remote]
https://raw.githubusercontent.com/wenbingkun/proxy-config/main/quantumultx/filter/repo.snippet, tag=仓库自定义规则, update-interval=86400, enabled=true
```

修改 `rules/` 下的规则后，按[日常维护](../rules/README.md#日常维护)生成 `filter/repo.snippet` 并合入 `main`，QX 会在后续按配置刷新（示例间隔 24 小时）成功加载时取得新规则；也可手动触发「更新资源」。这只更新 snippet 的内容；本地 `bootstrap.conf` 的策略组和资源行不会随之改变，见[日常维护](../rules/README.md#日常维护)末尾的同步边界说明。

## 兼容与已知限制

- **旧路径兼容**：旧 `AmapPageCleanup.conf`、`StartUpGaps.conf`、`UmetripAds.conf` 及其他已替换资源仍保留公开路径供回滚，但不要与当前同 App 入口同时启用（高德不再单独加载页面净化，航旅新旧入口也不并用）。
- **验证边界与已知残留**：高德合并版在 Surge 验收通过，用户随后反馈 QX / Loon 实测正常（模拟测试只证明接口处理和业务字段保护，后续版本仍须真机复测）。微博国际版当前效果差异已接受；微信小程序（问卷管家）开屏仍有残留；一嗨只匹配四张已验证投放图片，新素材需补充。
- **冻结副本与脚本行为**：`ddgksf2013.top` 迁移维护期间不可达，运行资源均使用冻结副本，未取得的上游新版不视为已同步。知乎托管脚本保留外链原 HTTP(S) 协议、解码目标一次（非 HTTP(S)、重复或不合法目标返回 400），搜索推荐按 JSON 字段处理；航旅 `umetrip-safe.js` 无改动时透传，有改动但含不安全整数时保留原响应并记录原因（可能保留广告），旧脚本路径保留供回滚。
