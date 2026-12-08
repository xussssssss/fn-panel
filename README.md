# 飞牛 NAS 运维面板（fnPanel）

按《飞牛 NAS 运维面板-0→1 产品规划 v0.2》与《UI 设计方案 v1.1》落地的 MVP 工程。
**后端仅 Python 标准库、前端原生 ES Modules、SQLite WAL、零 pip 运行时依赖**，以 `.fpk` 安装为前提。

## 目录结构

```
fn-panel/
├── manifest / ICON.PNG / ICON_256.PNG   # .fpk 包元数据与图标
├── config/{privilege,resource}          # 专用包用户 / 最小资源声明
├── cmd/                                 # 9 个生命周期脚本（main 覆盖 start/stop/status）
├── wizard/                              # 安装/升级/卸载/配置向导
├── app/
│   ├── ui/config                        # 统一网关入口（gatewayPrefix + gatewaySocket）
│   ├── ui/images/                       # 桌面入口图标
│   ├── server/                          # 后端（标准库）
│   │   ├── config.py                    # 环境变量配置 + 路径解析
│   │   ├── db.py                        # SQLite WAL + 线程本地连接 + 写串行化
│   │   ├── auth.py                      # 身份信任链 + 会话 + 保底规则
│   │   ├── rbac.py                      # 3 角色 × 9 权限点（27 格，同源规则）
│   │   ├── audit.py                     # 审计日志
│   │   ├── collectors.py                # /proc + statvfs 采集（字段兜底）
│   │   ├── services.py                  # systemd 服务管理（超时以后端为准）
│   │   ├── logs.py                      # journalctl 日志检索
│   │   ├── plugins.py                   # 插件框架 + 能力声明 + 生命周期
│   │   ├── stream.py                    # SSE 心跳与广播
│   │   ├── server.py                    # HTTP 路由 + 静态 + API + 微应用代理
│   │   ├── verify.py                    # 内置自检
│   │   └── __main__.py                  # CLI 入口
│   └── www/                             # 前端（无构建，ES Modules）
│       ├── index.html                   # 10 视图高保真界面
│       ├── css/tokens.css               # 设计令牌 + 组件样式（深浅主题）
│       ├── js/{api,store,ui,views,main}.js
│       └── microapps/{docker,cron,wol,network}/  # 4 个微应用前端
├── microapps/                           # 微应用源码（各自独立 .fpk 项目）
│   ├── docker/                          # P1 示范：容器管理
│   ├── cron/                            # P2：定时任务（schedule.manage）
│   ├── wol/                             # P2：WOL 唤醒（wol.send）
│   └── network/                         # P2：网络信息（network.read，只读）
│       ├── manifest / config_privilege.json / manifest_meta.json
│       ├── app.py                       # 独立后端：HTTP/JSON 契约，contract_version=1
│       └── index.html / bridge.js       # 前端 + postMessage host bridge
├── tests/                               # pytest：权限矩阵 / 身份 / 采集 / 插件
└── scripts/
    ├── make_icons.py                    # 标准库生成图标
    ├── verify_ui.mjs / verify_microapp.mjs / verify_gateway.mjs / verify_p2.mjs  # Playwright 回归
    └── verify_all.py                    # 一键验证入口（8 组）
```

## 本地开发（Windows / 无 fnOS）

开发模式自动启用 TCP + mock 数据，不会读取真实系统指标：

```bash
python -m app.server --port 8090
# 浏览器打开 http://127.0.0.1:8090
```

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
# 全量：fnOS 静态校验 + 自检 + pytest + UI 回归(20) + 微应用(6) + P2(15) + 网关(9)
python scripts/verify_all.py

# 快速：仅静态 + 自检 + pytest（不启浏览器）
python scripts/verify_all.py --quick
```

单项：

```bash
python -m app.server --verify                 # 后端自检 10 项
python -m pytest tests/ -q                    # 单测 17 项
node scripts/verify_ui.mjs                    # UI 回归 20 项（需先启动 8090）
node scripts/verify_microapp.mjs              # Docker 微应用回归 6 项
node scripts/verify_p2.mjs                    # P2 微应用回归 15 项（需先启动 8090+5802/5803/5804）
node scripts/verify_gateway.mjs              # 网关前缀模式回归 9 项
python C:/Users/Administrator/.workbuddy/skills/fnos-app-dev/scripts/check_fpk_project.py .
```

测试依赖（仅开发期，运行时零依赖）：`pip install pytest`；浏览器回归依赖项目已有的 `playwright`。

## 打包与安装（fnOS 设备）

1. 在 fnOS 设备准备 `python312` 运行时（manifest 已声明 `install_dep_apps=python312`）。
2. 打包：`python scripts/build_fpk.py`（标准库实现，产物在 `dist/fnpanel.fpk`；自动排除 node_modules、测试、运行时数据与文档）。也可在 fnOS 设备上用 `fnpack build`。
3. 安装：应用中心 → 手动安装 → 选择生成的 `.fpk`；或 `appcenter-cli install-fpk dist/fnpanel.fpk -v 1`。
4. 入口：桌面「飞牛运维面板」，路径 `/app/fnpanel`，走统一网关（复用 NAS 登录态，注入 `X-Trim-*` Header）。
5. 服务监听 `${TRIM_APPDEST}/app.sock`；数据落在 `${TRIM_PKGVAR}`；日志在 `${TRIM_PKGTMP}`。

打包前静态校验应为 `0 ERROR`（当前 25 PASS / 0 WARN / 0 ERROR）。

> **签名说明**：当前 `.fpk` 是未签名本地调试包，仅用于手动安装测试，不要公开发布。正式发布需在 fnOS 开发者平台申请开发者证书，用 `fnpack cert import -key ... -crt ...` 导入后执行 `fnpack build --cert ... --key ...`。

### 安装排障

若应用中心提示「执行脚本出错且原因未知」，这是 fnOS 对所有生命周期脚本非零退出的笼统提示。排查方式：

1. 查看真实错误：所有 `cmd/` 脚本已把诊断写入 `TRIM_TEMP_LOGFILE`，在设备上查应用日志（`/var/log/apps/fnpanel.log` 或应用中心「上报失败」里的日志）。
2. 本包已做针对性修复：manifest 改为官方 `key = value` 无引号格式；`install_init`/`install_callback` 等在数据目录尚未授权给包用户时不再 `exit 1`；移除了 `install_dep_apps=python312` 硬依赖（有 python312 用之，否则用系统 python3）；`cmd/main` 兼容开发布局与安装后 `target/` 布局。
3. 本地复现：把 `.fpk` 解包到 `target/`，设 `TRIM_APPDEST`/`TRIM_PKGVAR`/`TRIM_PKGTMP` 后逐个执行 `cmd/` 脚本，验证退出码与日志。

### 打开显示 `{"error": "资源不存在"}` 的修复

fnOS 统一网关把 `/app/fnpanel/...` 整段路径转发到 Unix Socket，后端必须剥离 `FNPANEL_GATEWAY_PREFIX`（默认 `/app/fnpanel`）后再路由；前端则全部改用相对路径（`api/session`、`js/main.js`、`microapps/docker/index.html`），由后端在首页注入 `<base href="/app/fnpanel/">` 决定前缀。微应用通过 host bridge 下发的 `apiBase` 拼 API 路径。本地开发无前缀时 base 为 `/`，两种模式同一套代码。回归入口：`node scripts/verify_gateway.mjs`（9 项，覆盖网关前缀下的首页/API/资源/视图/微应用）。

## 安全边界（不可裁剪）

- **身份**：只信任网关注入的 `X-Trim-*`，客户端伪造 Header 在服务要求鉴权的接口上无效；直连端口无网关 Header 时拒绝访问。
- **权限**：27 格矩阵从 `role_permission` 表读取，UI 展示与服务端校验同源；越权返回 403 + 写 `access_denied` 审计；前端不隐藏无权限入口。
- **保底**：最后一个 admin 不可降级或停用；fnOS `Isadmin=true` 自动获得 admin。
- **会话**：角色变更后旧会话立即失效（签名含 role）；CSRF token 随会话下发，写操作必须携带。
- **插件**：官方来源 + 能力逐项确认 + 风险三级色标；未验证来源与自研包默认关闭；审计全量覆盖写操作。
- **诚实边界**：标准库无进程级沙箱，插件进程拥有包用户权限——对外不宣称"安全沙箱"，靠系统用户隔离 + 签名 + 用户知情 + 审计降低风险。

## 环境变量

| 变量 | 说明 | 默认 |
|---|---|---|
| `FNPANEL_DATA_DIR` / `TRIM_PKGVAR` | 数据目录 | 包内 `data/` |
| `FNPANEL_SOCKET` | Unix Socket 路径（网关模式） | 无（走 TCP） |
| `FNPANEL_HOST` / `FNPANEL_PORT` | 开发监听 | 127.0.0.1:8080 |
| `FNPANEL_DEV_MODE` | 强制开发模式 | Windows 下自动开启 |
| `FNPANEL_MOCK_DATA` | 使用演示数据 | Windows 下自动开启 |
| `FNPANEL_PLUGIN_DEV_MODE` | 允许未验证来源插件 | false |
| `FNPANEL_DOCKER_URL` | Docker 微应用上游地址 | http://127.0.0.1:5801 |
| `FNPANEL_CRON_URL` | 定时任务微应用上游地址 | http://127.0.0.1:5802 |
| `FNPANEL_WOL_URL` | WOL 微应用上游地址 | http://127.0.0.1:5803 |
| `FNPANEL_NETWORK_URL` | 网络信息微应用上游地址 | http://127.0.0.1:5804 |
| `FNPANEL_GATEWAY_PREFIX` | 网关前缀（剥离转发路径 + 生成资源 base，须与 app/ui/config 的 gatewayPrefix 一致） | /app/fnpanel |
| `FNPANEL_SESSION_SECRET` | 会话签名密钥（生产必须设置） | 进程内临时值 |

> 生产环境务必设置 `FNPANEL_SESSION_SECRET`，否则进程重启会使所有会话失效。
