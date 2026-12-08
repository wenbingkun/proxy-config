# ShellCrash 路由器接入

> 返回 [总览](../../README.md)。下文仓库命令均在仓库根目录执行。

本目录采用以下配置所有权：

- 仓库负责 `proxy-providers`、策略组、rule-provider 和路由规则。
- ShellCrash 继续负责端口、DNS、TUN、sniffer、控制器、管理密钥和防火墙。
- 真实订阅 URL 只保存在路由器本地，不进入 Git。

因此必须保持 ShellCrash 的默认“配置覆写”开启。两个 `config-router*.template.yaml`
都是策略模板，不能在禁用覆写模式下作为完整 Mihomo 配置直接运行。

## 1. 检查设备状态

在路由器执行以下只读命令：

```sh
SC="${CRASHDIR:-/data/other_vol/ShellCrash}"
printf 'CRASHDIR=%s\n' "$SC"
grep -E '^(versionsh_l|crashcore|disoverride|dns_mod|redir_mod)=' "$SC/configs/ShellCrash.cfg"
grep -E '^(TMPDIR|BINDIR)=' "$SC/configs/command.env"
```

确认：

- `crashcore=meta`，即使用 Mihomo 内核；
- 没有 `disoverride=1`；
- `CRASHDIR`、`TMPDIR` 和 `BINDIR` 指向真实安装目录；
- 已使用过的设备应能正常启动；全新安装暂时没有 `CrashCore` 和
  `yamls/config.yaml` 是正常状态。

不要把包含 `Url`、`Https`、订阅地址或管理密钥的配置输出到公开日志。

## 2. 生成公开模板

在仓库工作区执行：

```sh
python3 scripts/build_router_config.py
python3 scripts/build_router_config.py --check
```

生成两个公开模板：

- `mihomo/shellcrash/config-router-single.template.yaml`：只有 `Sub`；
- `mihomo/shellcrash/config-router.template.yaml`：包含 `Sub` 和 `Sub2`。

两个模板都：

- 来自现有 `mihomo/verge/config.yaml`，不是第二份手工维护的配置；
- 展开了 YAML 锚点和合并键，避免 ShellCrash 拆分区块后引用失效；
- 只包含 ShellCrash 默认覆写流程会保留的策略区块；
- 只使用对应数量的公开占位 URL，通过 Mihomo 校验后才允许提交。

## 3. 全新安装

全新安装不需要手工安装核心，也不需要先在 ShellCrash 导入其他配置。
当设备同时没有旧配置和核心时，部署脚本会：

1. 下载并注入经过 CI 的 Mihomo 与 ShellCrash 官方覆写测试的公开模板；
2. 原子写入 `$CRASHDIR/yamls/config.yaml`；
3. 调用 ShellCrash 启动，由 ShellCrash 自行下载匹配设备架构的核心；
4. 默认等待最多 120 秒后确认 `CrashCore` 进程。

只有“没有旧配置”时才允许无设备核心引导。后续更新如果找不到核心会直接
失败并保留当前配置，避免未经设备内核校验就覆盖可用配置。

## 4. 创建路由器私密参数

把 `providers.env.example` 复制到路由器的持久化私密目录，例如：

```sh
mkdir -p "$CRASHDIR/private"
cp providers.env.example "$CRASHDIR/private/providers.env"
chmod 600 "$CRASHDIR/private/providers.env"
```

编辑 `providers.env`，设置实际的 `SHELLCRASH_DIR` 和 `SUB_URL_1`。
`SUB_URL_2` 可选：留空时脚本自动下载单订阅模板；填写后自动使用双订阅模板。
不要把该文件放回仓库或发送到日志。

后续更新会依次检查 ShellCrash 运行时的 `CrashCore`，以及持久目录中的
`CrashCore`、`CrashCore.raw` 和 `CrashCore.upx`。如果设备只保留了压缩的
`CrashCore.gz` 或 `CrashCore.tar.gz`，请先正常启动一次 ShellCrash，或通过
`MIHOMO_BIN` 指定其他可执行的 Mihomo 路径。

## 5. 首次部署

把 `mihomo/shellcrash/deploy.sh` 复制到路由器持久化目录（文件名沿用 `deploy_shellcrash_config.sh`），然后执行：

```sh
chmod 700 /path/to/deploy_shellcrash_config.sh
/path/to/deploy_shellcrash_config.sh "$CRASHDIR/private/providers.env"
```

路由器无法访问 `raw.githubusercontent.com` 时，可以在 `providers.env` 中临时把
`TEMPLATE_URL` 指向 jsDelivr 上的**固定提交**（不要用会被缓存的 `@main`），模板文件须与订阅数一致。
下面两行**只选一行**并替换 `<commit>`，不要同时复制，否则后一行会覆盖前一行：

```sh
# 单订阅（SUB_URL_2 为空）
TEMPLATE_URL='https://cdn.jsdelivr.net/gh/wenbingkun/proxy-config@<commit>/mihomo/shellcrash/config-router-single.template.yaml'
# 双订阅
TEMPLATE_URL='https://cdn.jsdelivr.net/gh/wenbingkun/proxy-config@<commit>/mihomo/shellcrash/config-router.template.yaml'
```

这是固定版本的应急方式：之后每次部署都只会拿到该提交的模板，不会跟进 `main` 上的后续策略更新。
需要更新时手动改成新的提交，或在网络恢复后删除这一行，恢复默认的 `main` 来源。

部署脚本会按顺序执行以下 10 步：

1. **加锁并下载模板**：用 `curl` 下载公开模板到临时目录（依赖 `curl`，不再回退 `wget`）。
   - 下载超时为连接 15 秒、总时长 120 秒（只覆盖下载阶段，不是整次部署总时限）；失败只报 `curl` 退出码（28 为超时），不打印模板 URL，并在停止服务或替换当前配置前退出。
   - 若配置了可选的 `TEMPLATE_SHA256`，会在加锁前先检查摘要格式和 `sha256sum` 可用性，下载后严格比对（切换单/双订阅或更换模板提交时记得同步更新或清空它）。
2. **校验占位符**：核对模板与单/双订阅模式一致，且每个必需占位符只出现一次。
3. **注入订阅**：把真实订阅 URL 注入模板，全程不写入日志。
4. **内核预检**：用设备上的 Mihomo / `CrashCore` 执行 `-t` 校验语法。
5. **按需失效旧缓存**：备份当前配置，并对比新旧配置中的 `Sub` / `Sub2` URL；只有 URL 变动、新增或移除时，才停止 ShellCrash、临时备份并清掉对应的 `cache/proxy-providers/sub.yaml` 或 `sub2.yaml`，未变动的缓存保持不动。
6. **原子替换配置**：原子写入 `$CRASHDIR/yamls/config.yaml`；若 `command.env` 显式定义了独立 `TMPDIR`（非 `/`、非 `/tmp`），同步清掉陈旧的 `$TMPDIR/error.yaml`。
7. **启动并巡检状态**：调用 ShellCrash 启动服务，并在启动后、等待后与 provider 校验后反复检查 `$TMPDIR/error.yaml`（ShellCrash 覆写校验失败回退基础配置的标记）和 `CrashCore` 进程是否存活。
8. **等待节点就绪**：对新增或 URL 变化的 provider，等待缓存生成并确认至少包含一个节点。
9. **异常自动回滚**：一旦遇到启动失败、`error.yaml` 覆写回退、`CrashCore` 退出或 provider 超时，立即停止核心，把失败现场存到受控临时目录（`$deploy_tmp_dir/error.yaml`，权限 `600`），恢复上一份配置与被失效的旧缓存并重启旧配置。
   - 旧配置也起不来或重启后再次出现 `error.yaml` 时，脚本会保留恢复材料并明确报错；全新安装没有旧配置可回滚时，检测到 `error.yaml` 也会停掉核心，不会静默停在基础配置上。
   - 路由器 `/tmp` 通常是内存盘（tmpfs），想在回滚失败后跨重启留住现场，可在 `providers.env` 里设置 `SHELLCRASH_TMP_ROOT` 指向持久卷目录。
10. **清理失效的美区固定选择缓存**：若配置中 `🇺🇸 美国节点` 为 `fallback` 且 `ShellCrash.cfg` 配置了 `db_port`，脚本会在启动成功后按 `SHELLCRASH_RECONCILE_WAIT`（默认 10 秒）轮询本机控制接口（`-q --noproxy '*'` 强制直连本机，避免代理环境变量泄漏鉴权头），并在截止边界补做一次限时最终查询以覆盖慢订阅在末次等待期间完成 `store-selected` 恢复的场景；仅当严格校验后的响应确认 `type=Fallback` 且存在**不在当前候选列表内**的旧 `fixed` 名称（例如从旧版 `select` 或旧嵌套子组升级时残留）时，自动调用 `DELETE /proxies/%F0%9F%87%BA%F0%9F%87%B8%20%E7%BE%8E%E5%9B%BD%E8%8A%82%E7%82%B9` 恢复自动故障转移，保留合法手动锁定及其他策略组的选择记忆（若本机控制接口不可达、认证文件准备失败，或截至等待窗口结束仍未出现 `fixed` 缓存，均会明确提示手动清理命令与 `SHELLCRASH_RECONCILE_WAIT` 调整方式，不会静默忽略，也不会错误回滚或报部署失败）。

本次部署的自动回滚备份位于：

```text
$CRASHDIR/yamls/config.yaml.bak.proxy-config
```

注意它**只服务于本次部署**，下次一跑就会覆盖，不能当长期回滚点。需要手工回滚或做回滚演练时，务必在**部署前**另存一份固定备份并记下哈希。

下载、占位符检查或 Mihomo `-t` 校验失败时，当前运行配置毫发无损。平时换机场、单订阅切双订阅或切回单订阅，直接改 `providers.env` 重跑脚本就行，不用手动停 ShellCrash 或清缓存。

provider 获取默认最多等 60 秒（可在 `providers.env` 里用 `SHELLCRASH_PROVIDER_WAIT` 调整）。如果机场后台没开「订阅导入 / 客户端导入」开关、链接失效，或路由器连不上订阅地址，脚本会明确指出是 `Sub`、`Sub2` 还是两者都失败，并自动回滚，错误日志不会泄漏订阅 URL。

## 6. 配置定时更新

在 ShellCrash 的任务管理中添加自定义命令，命令内容与首次部署相同，再按需要设置每日或每周运行。

不要同时启用 ShellCrash 内置的“更新在线订阅并重启服务”任务。该任务会直接重新下载公共模板，从而绕过本地私密注入。配置更新必须只有一个写入者。

建议先手工运行数次并完成一次路由器重启测试，再开启定时任务。

## 7. 米家与 DNS

默认覆写模式下，仓库模板里的 DNS、fake-IP、TUN 和 sniffer 参数不会成为最终运行值。相关兼容调整应放在 ShellCrash 本地配置，例如：

```text
$CRASHDIR/configs/fake_ip_filter.list
$CRASHDIR/yamls/user.yaml
```

当前核对的 ShellCrash 官方 `fake_ip_filter.list` 已包含 `Mijia Cloud` 和
`+.market.xiaomi.com`，sniffer 也默认跳过 `Mijia Cloud`。先使用这些官方
兼容项；只有日志证明仍有问题时，才向本地过滤列表或共享规则添加更具体的域名。

先通过日志区分 DNS/fake-IP、sniffer 和路由策略问题，再决定是否向共享 `rules/` 增加米家直连规则。不要一次性加入未经验证的广泛域名清单。

2026-09-17 DNS 误分流的历史排查与设备修复记录已移出仓库，可在提交 `b196caf` 的 `clash/shellcrash/archive/` 中查阅。

## 8. 更新与回滚验证

设备验收进度：

- [x] 重启路由器，确认 ShellCrash 使用最后一次成功配置自动恢复服务。
      2026-09-01 固件从 1.1.26 升级到 1.1.96 触发真实重启，重启后 ShellCrash 自动拉起
      并加载最后一次成功部署的配置，代理策略组、规则集与订阅节点均正常；SSH 固化
      （`nvram ssh_en` + dropbear 启动脚本补丁 + `ssh_patch.sh`）同样自动恢复，
      dropbear 主机密钥与 `/data/etc/dropbear/` 中的持久化备份一致。
- [ ] 在可控窗口演练一次失败回滚：部署前另存固定备份并记录哈希，准备不经过代理的恢复渠道；
      确认自动回滚恢复了配置和 provider 缓存、旧配置重新启动，并记录 DNS/网络的中断时长和最终恢复情况。

完成回滚演练后，再启用长期定时更新任务。

每次调整生成或部署逻辑后至少验证：

```sh
python3 tests/test_deploy_shellcrash.py
```

- 连续执行部署两次结果一致；
- 无效模板和无效订阅不会覆盖现有配置；
- 重启路由器后 ShellCrash 能使用最后一次成功配置启动；
- Windows、Quantumult X 和路由器仍从相同的 `rules/` 源获得自维护规则；
- 日志、Git diff 和 Git 历史中没有真实订阅 URL。


### 部署安全与锁回收边界

- **传输与凭据**：模板只允许 HTTPS，重定向也不允许降级；私密 env 按指定本地路径加载。回滚材料可能包含私密订阅，同样只留设备本地。
- **锁与进程归属**：锁文件记录 PID、Linux 启动身份与 boot ID；能证明旧进程已退出的锁会自动回收，没有所有者或无法核实的旧锁需人工确认，不会盲删。
- **信号与失败回滚**：收到 `HUP` / `INT` / `TERM` 或执行失败时，在部署事务内先停核心、恢复旧配置与变更的订阅缓存，再重启旧配置；恢复失败会明确报错并保留临时恢复材料（不代表真实设备已恢复）。全新安装无旧配置可回滚时，失败会停掉核心并保留新配置供人工启动。
- **断电 / `SIGKILL` 限制**：`SIGKILL` 和意外断电无法触发信号回滚；后续旧锁回收也不等于自动还原断电前的事务，仍需核对部署前的固定备份与当前配置。

> **`🇺🇸 美国节点` 自动故障转移与空组行为**：双订阅模板中 `Sub2` 已在 provider 级剔除高倍率节点且仅由 `🇺🇸 美国节点`（单层 `fallback`、`proxies: [REJECT]`、`use: [Sub, Sub2]`）引用，其余全部策略组仅用 `Sub`（保持 32 基础组 + 显式 `GLOBAL` 组；单订阅模板自动裁为 `use: [Sub]`）。`🇺🇸 美国节点` 正常态跳过首位 `REJECT` 并按序优先 `Sub` 美区节点，仅当 `Sub` 美区全不可用或为空时自动切至 `Sub2` 1x 美区；订阅为空、过滤全空或节点全挂时严格回落 `REJECT` 而不隐式回退 `COMPATIBLE` / 直连（同时保护引用 `🇺🇸 美国节点` 的 12 个策略组；其余 14 个无静态 `REJECT` 的 `use:` 组不在该保证范围内）。
