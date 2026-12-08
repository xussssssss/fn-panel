# 飞牛 NAS 运维面板（fnPanel）

按《飞牛 NAS 运维面板-0→1 产品规划 v0.6》与《UI 设计方案 v1.3 正式版》落地。
**后端仅 Python 标准库、前端原生 ES Modules、SQLite WAL、零 pip 运行时依赖**，以 `.fpk` 安装为前提，兼容通用 Linux。

**v0.6 架构反转（本轮实现主程序）**：主程序改为**零界面内核**——只提供 HTTP API、鉴权审计、SQLite、微应用宿主与 CLI，不再返回自带首页。根路径 `/` 在 shell 微应用未装/已停/异常时返回纯文本 CLI 引导，健康时 302 跳转到 shell 微应用。生命周期四动作由 `LifecycleManager` 唯一实现，CLI 与 Web 商店共用同一套状态机与审计。界面仍是既有微应用资源（`/shell/` 入口），本轮不动界面代码。

v0.4 功能范围保持不变：18 项功能全部纳入，界面六组语义导航；本轮聚焦主程序内核，UI v1.3 界面作为 shell 微应用保留。

## 目录结构

```
fn-panel/
├── manifest / ICON.PNG / ICON_256.PNG   # .fpk 包元数据与图标
├── config/{privilege,resource}          # 专用包用户 / 最小资源声明
├── cmd/                                 # 生命周期脚本（main 覆盖 start/stop/status；cli 为 v0.6 CLI 入口）
├── wizard/                              # 安装/升级/卸载/配置向导
├── app/
│   ├── ui/config                        # 统一网关入口（gatewayPrefix + gatewaySocket）
│   ├── server/                          # 后端（标准库）
│   │   ├── config.py                    # 环境变量配置 + 路径解析
│   │   ├── db.py                        # SQLite WAL + 增量迁移 + 分类保留期
│   │   ├── auth.py                      # 双轨身份 + PBKDF2 + 会话 + 保底规则
│   │   ├── rbac.py                      # 3 角色 × 13 权限点三态矩阵（39 格）
│   │   ├── audit.py                     # 审计日志（auth_source 标记）
│   │   ├── lifecycle.py                 # v0.6 生命周期内核：三维状态 + 四动作状态机
│   │   ├── cli.py                       # v0.6 CLI：fnpanel microapp add/start/stop/disable/delete/list/status
│   │   ├── plugins.py                   # 强制签名 + 隔离区 + 能力声明
│   │   ├── files.py                     # 文件浏览/分块读写（路径穿越防护）
│   │   ├── backup.py                    # 备份/快照（白名单命令，禁 shell=True）
│   │   ├── platform.py                  # 反代/证书/多主机/许可/系统账号/通用 Linux
│   │   ├── collectors.py / services.py / logs.py / stream.py
│   │   ├── server.py                    # HTTP 路由 + 静态 + API + 微应用代理
│   │   └── verify.py                    # 内置自检（28 项）
│   └── www/                             # 前端（无构建，ES Modules）
│       ├── index.html                   # 六组语义侧栏 + 高保真页 + 统一功能模板容器
│       ├── css/tokens.css               # 设计令牌（深浅主题）
│       ├── js/{api,store,ui,views,main}.js
│       └── microapps/{docker,cron,wol,network}/  # 4 个微应用前端
├── microapps/                           # 微应用源码（各自独立 .fpk 项目）
├── tests/                               # pytest：权限/身份/插件/文件/备份/许可
└── scripts/
    ├── verify_ui.mjs / verify_microapp.mjs / verify_gateway.mjs / verify_p2.mjs
    ├── verify_v06.mjs                   # v0.6 零界面根路径 + 生命周期 API 回归（8 项）
    ├── verify_all.py                    # 一键验证（9 组）
    └── build_fpk.py                     # 标准库打包（Windows 可用）
```

## 本地开发（Windows / 无 fnOS）

开发模式自动启用 TCP + mock 数据，不会读取真实系统指标：

```bash
python -m app.server --port 8090
# 根路径 http://127.0.0.1:8090  ->  零界面 CLI 引导文本
# shell 微应用资源 http://127.0.0.1:8090/shell/  ->  界面
```

**v0.6 CLI（主管理入口）**：直接调用 LifecycleManager，与 Web 商店同源。

```bash
python -m app.server.cli microapp list --json           # 列出（机器可读）
python -m app.server.cli microapp add ./pkg --id shell --role shell \
    --signature <HMAC> --capabilities metrics.read --yes
python -m app.server.cli microapp start shell            # 启动
python -m app.server.cli microapp stop shell             # 停止（保留入口）
python -m app.server.cli microapp disable shell          # 关闭（隐藏入口）
python -m app.server.cli microapp status shell --json    # 三维状态 + 健康检查
python -m app.server.cli microapp delete shell --yes     # 删除（需显式确认，数据保留）
# 退出码：0 成功 / 1 业务失败 / 2 参数错误 / 3 状态冲突
```

fnOS 安装后使用 `cmd/cli`（内部自动定位模块与数据目录）。签名密钥走 `FNPANEL_PLUGIN_SIGNING_KEY`，不得硬编码。

启动微应用后端（可选，各自独立进程；不启动时对应视图显示空态）：

```bash
FNPANEL_DOCKER_MOCK=true  python microapps/docker/app.py   # 5801
FNPANEL_CRON_MOCK=true    python microapps/cron/app.py     # 5802
FNPANEL_WOL_MOCK=true     python microapps/wol/app.py      # 5803
FNPANEL_NETWORK_MOCK=true python microapps/network/app.py  # 5804
```

主程序经通用代理 `/api/microapp/{id}/{resource}` 聚合各微应用；`/api/containers` 为 Docker 兼容别名。

## 一键验证

```bash
# 全量：静态校验 + 自检 + pytest + v0.6内核(8) + UI(37) + Docker(6) + P2(15) + 网关(11)
python scripts/verify_all.py

# 快速：仅静态 + 自检 + pytest（不启浏览器）
python scripts/verify_all.py --quick
```

单项：

```bash
python -m app.server --verify                 # 后端自检 28 项
python -m pytest tests/ -q                    # 单测 39 项
node scripts/verify_v06.mjs                   # v0.6 内核回归 8 项
node scripts/verify_ui.mjs                    # UI 回归 37 项
node scripts/verify_microapp.mjs              # Docker 微应用回归 6 项
node scripts/verify_p2.mjs                    # P2 微应用回归 15 项
node scripts/verify_gateway.mjs              # 网关前缀模式回归 9 项
python C:/Users/Administrator/.workbuddy/skills/fnos-app-dev/scripts/check_fpk_project.py .
```

测试依赖（仅开发期，运行时零依赖）：`pip install pytest`；浏览器回归依赖项目已有的 `playwright`。

## 打包与安装（fnOS 设备）

1. 打包：`python scripts/build_fpk.py`（标准库实现，产物在 `dist/fnpanel.fpk`；自动排除 node_modules、测试、运行时数据与文档）。也可在 fnOS 设备上用 `fnpack build`。
2. 安装：应用中心 → 手动安装 → 选择生成的 `.fpk`；或 `appcenter-cli install-fpk dist/fnpanel.fpk -v 1`。
3. 入口：桌面「飞牛运维面板」，路径 `/app/fnpanel`，走统一网关（复用 NAS 登录态，注入 `X-Trim-*` Header）。
4. 服务监听 `${TRIM_APPDEST}/app.sock`；数据落在 `${TRIM_PKGVAR}`；日志在 `${TRIM_PKGTMP}`。

打包前静态校验应为 `0 ERROR`（当前 25 PASS / 0 WARN / 0 ERROR）。

> **签名说明**：当前 `.fpk` 是未签名本地调试包，仅用于手动安装测试，不要公开发布。正式发布需在 fnOS 开发者平台申请开发者证书，用 `fnpack cert import -key ... -crt ...` 导入后执行 `fnpack build --cert ... --key ...`。

### 安装与网关排障

- 提示「执行脚本出错且原因未知」：查 `TRIM_TEMP_LOGFILE` 指向的日志；本包已修复 manifest 格式、安装期权限与非零退出问题。
- 打开显示 `{"error":"资源不存在"}`：后端必须剥离 `FNPANEL_GATEWAY_PREFIX`，前端用相对路径 + `<base href="/app/fnpanel/">`；微应用用 host bridge 下发的 `apiBase`。回归入口 `verify_gateway.mjs`。
- `invalid token` = 未登录 NAS；`Not Found` = 网关未转发到 socket，需看 F12 Network 确认请求是否到达 `/app/fnpanel/api/*`。

## 安全边界（不可裁剪）

- **双轨身份**：网关 Header 优先、客户端伪造 `X-Trim-*` 一律丢弃；自有账号仅用于非网关入口；两轨并存取较低权限并写 `auth_conflict`。
- **权限**：39 格（13 权限点 × 3 角色）三态矩阵从 `role_permission` 表读取（2 允许 / 1 受限 / 0 拒绝），UI 与服务端同源；`plugin.delete` 仅 admin 可用；`viewer` 的文件管理为"可浏览不可写"；越权 403 + `access_denied` 审计。
- **生命周期**：四动作 `add/start/stop/disable/delete` 由 `LifecycleManager` 唯一实现；三维状态 installed/enabled/runtime 正交；非法转换 409、幂等不写审计、健康检查失败自动关闭、状态不一致以安装态为准修复；CLI 与 Web 商店 API 共用同一内核，CLI 审计标记 `auth_source=cli`。
- **保底**：最后一个 admin 不可降级或停用；fnOS `Isadmin=true` 自动获得 admin。
- **密码**：PBKDF2-HMAC-SHA256 加盐 200k 次，明文零落库；角色变更后旧会话立即失效；写操作必须携带 CSRF token。
- **插件**：自研包默认开启但**强制签名**，未签名/签名不合法进隔离区且不可加载，写 `plugin_quarantined`；能力逐项确认 + 风险三级色标。
- **文件/备份**：路径规范化 + 拒绝 `..` + 根目录白名单；备份仅 `rsync`/`tar`/`btrfs` 白名单命令，`shell=False`，参数危险字符拒绝。
- **系统账号**：默认关闭（`FNPANEL_SYSACCOUNT_ENABLED`），仅白名单命令，审计 180 天；上线前需安全评审。
- **诚实边界**：标准库无进程级沙箱，插件在当前用户权限下拥有本机代码执行能力，对外不宣称"安全沙箱"。

## 环境变量

| 变量 | 说明 | 默认 |
|---|---|---|
| `FNPANEL_DATA_DIR` / `TRIM_PKGVAR` | 数据目录 | 包内 `data/` |
| `FNPANEL_SOCKET` | Unix Socket 路径（网关模式） | 无（走 TCP） |
| `FNPANEL_HOST` / `FNPANEL_PORT` | 开发监听 | 127.0.0.1:8080 |
| `FNPANEL_DEV_MODE` / `FNPANEL_MOCK_DATA` | 开发模式 / 演示数据 | Windows 下自动开启 |
| `FNPANEL_SESSION_SECRET` | 会话签名密钥（生产必须设置） | 进程内临时值 |
| `FNPANEL_PLUGIN_SIGNING_KEY` | `.fplugin` HMAC 签名密钥（未配置则全部签名失败） | 无 |
| `FNPANEL_LICENSE_KEY` | 授权码 HMAC 密钥（未配置则付费体系不启用） | 无 |
| `FNPANEL_FILE_ROOTS` | 文件管理允许根目录（`;` 分隔） | 数据目录 |
| `FNPANEL_SYSACCOUNT_ENABLED` | 启用系统账号管理（需安全评审） | false |
| `FNPANEL_SYSACCOUNT_HELPER` | 受控提权辅助脚本路径 | 无（直接白名单命令） |
| `FNPANEL_CERTBOT_BIN` / `FNPANEL_BIN_RSYNC` 等 | 外部命令白名单路径 | 命令名 |
| `FNPANEL_DOCKER_URL` / `FNPANEL_CRON_URL` / `FNPANEL_WOL_URL` / `FNPANEL_NETWORK_URL` | 微应用上游 | 5801–5804 |
| `FNPANEL_GATEWAY_PREFIX` | 网关前缀（须与 app/ui/config 一致） | /app/fnpanel |

> 生产环境务必设置 `FNPANEL_SESSION_SECRET`，否则进程重启会使所有会话失效。
> 数据库升级为增量迁移（只 ADD COLUMN / CREATE TABLE IF NOT EXISTS），旧版本安装可直接覆盖升级，配置不丢失。
