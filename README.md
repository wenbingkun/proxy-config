# Proxy Config

这是一个自用的公开代理配置仓库：维护一份共享规则源，生成 **Loon**、**Mihomo**（ShellCrash / Clash Verge Rev）、**Quantumult X**、**Surge** 四条客户端线的配置文件。仓库里只放可公开的配置逻辑，订阅链接、MitM 证书等私密信息一律留在设备本地。

**2026-12-24 起仅积极维护 Loon 与 ShellCrash 两条主力线**；Quantumult X、Clash Verge Rev（Windows）与 Surge 均已冻结（保留现有规则生成链与共享脚本兼容）。

## 客户端

| 客户端 | 设备 | 状态与加载方式 | 文档 |
|---|---|---|---|
| Loon（主力） | iPhone / iPad | 积极维护；本地 bootstrap + 远程规则 / 插件 | [loon/](loon/README.md) |
| ShellCrash（主力） | 路由器 | 积极维护；公开策略模板 + 路由器本地注入订阅 | [mihomo/shellcrash/](mihomo/shellcrash/README.md) |
| Quantumult X（已冻结） | iPhone / iPad | 2026-12-24 起冻结；本地 bootstrap + 远程 snippet | [quantumultx/](quantumultx/README.md) |
| Clash Verge Rev（已冻结） | Windows | 2026-12-24 起冻结；配置文件保留作路由器模板生成源 | [mihomo/verge/](mihomo/verge/README.md) |
| Surge（已冻结） | iPhone | 2026-10-24 起冻结；托管配置 + 本地分离配置 + 模块 | [surge/](surge/README.md) |

## 目录

```
proxy-config/
├── rules/            共享规则源（唯一编辑入口）→ rules/README.md
├── loon/             主力：bootstrap 模板、规则列表、冻结托管插件
├── mihomo/
│   ├── rules/        生成的 rule-provider 规则集（ShellCrash 主用，Verge 已冻结）
│   ├── verge/        Clash Verge 主配置（客户端已冻结，保留作路由器模板的生成源）
│   └── shellcrash/   主力：路由器模板、部署脚本、私密参数示例
├── quantumultx/      已冻结：bootstrap 模板、snippet（scripts/ 共用脚本仍随 Loon 维护）
├── surge/            模块已冻结：托管配置、bootstrap 模板、家庭模块、规则列表
├── scripts/          生成与巡检工具
├── tests/            回归测试
└── docs/design.md    设计思路与跨端策略约定
```

## 改规则

只改规则内容时（以下命令均在仓库根目录执行）：

```bash
vim rules/ai_extra.yaml              # 1. 编辑规则源
python3 scripts/build_rules.py       # 2. 生成四条客户端线的规则文件
sh scripts/check_all.sh              # 3. 提交前全量检查（任一失败即停）
```

如果动到了策略组、规则映射或主配置，还需要再跑一遍 `python3 scripts/build_router_config.py`，并按同步边界更新设备配置，具体见 [rules/README.md](rules/README.md)。

提交与合入遵循 [AGENTS.md](AGENTS.md#工作流程) 的独立审核与 PR 流程（独立审核通过后再在功能分支提交、开 PR 并经授权合入 `main`），合入后各设备按自己的刷新周期拉取更新。所有检查项都统一收在 `scripts/check_all.sh` 里，CI 也调用同一份脚本；其中 `tests/test_shellcrash_override.py` 依赖 Mihomo 核心和 ShellCrash 覆写脚本，由 CI 负责运行。

## 安全

以下内容**绝不提交**。已知的私密路径都已经加进 `.gitignore`，但它只按路径匹配、不看文件内容，提交前还是记得扫一眼 diff：

- `quantumultx/bootstrap.conf`、`loon/bootstrap.conf`、`surge/bootstrap.conf`（及 `surge/Airport.conf`、`surge/*.dconf`）：真实订阅、MitM、家庭 SSID
- `*.p12` / `*.pem` / `*.crt` / `*.key`：MitM 私钥与证书
- `mihomo/shellcrash/providers.env`：路由器订阅参数，仅存路由器本地（`600`）
- 任何订阅 token、Cookie、API Key

仓库内只保留占位符模板：`bootstrap.example.conf`、`config*.yaml`、`config-router*.template.yaml`、`providers.env.example`。

设计思路、跨端策略约定见 [docs/design.md](docs/design.md)。
