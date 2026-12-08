"""ThreadingHTTPServer 路由层：静态资源 + JSON API + SSE，零第三方依赖。"""
from __future__ import annotations

import json
import mimetypes
import threading
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

try:  # UnixStreamServer 在 Windows 上不存在，网关模式仅在 Linux 使用
    from socketserver import UnixStreamServer
except ImportError:  # pragma: no cover - Windows 开发路径
    UnixStreamServer = None  # type: ignore[assignment,misc]

from . import __version__
from . import (
    audit, auth, backup, collectors, db, files, lifecycle, logs, platform,
    plugins, rbac, services, stream,
)
from .config import Settings, runtime_info

settings: Settings | None = None
_tick = 0
_tick_lock = threading.Lock()

# P2 微应用注册表：id -> (上游 URL 环境变量, 默认端口, 前缀, 读权限, 写权限)
# 主程序经 HTTP/JSON 契约聚合独立微应用进程；写操作按最小权限点授权。
MICROAPPS: dict[str, dict[str, str | int]] = {
    "docker": {"env": "FNPANEL_DOCKER_URL", "port": 5801, "prefix": "containers",
               "read": "overview.read", "write": "service.control"},
    "cron":   {"env": "FNPANEL_CRON_URL", "port": 5802, "prefix": "jobs",
               "read": "overview.read", "write": "service.control"},
    "wol":    {"env": "FNPANEL_WOL_URL", "port": 5803, "prefix": "devices",
               "read": "overview.read", "write": "service.control"},
    "network": {"env": "FNPANEL_NETWORK_URL", "port": 5804, "prefix": "interfaces",
                "read": "overview.read", "write": "overview.read"},
}


def _s(settings_obj: Settings) -> Settings:
    if settings_obj is None:
        raise RuntimeError("Settings 未初始化")
    return settings_obj


class Handler(BaseHTTPRequestHandler):
    server_version = f"fnPanel/{__version__}"

    def log_message(self, fmt: str, *args: object) -> None:
        # 精简日志，避免刷屏
        print(f"[fnPanel] {self.address_string()} - {fmt % args}")

    # ---------- helpers ----------
    def _json(self, status: int, payload: object) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def _error(self, exc: auth.AuthError) -> None:
        self._json(exc.status, {"error": exc.message, "code": exc.status})

    def _text(self, status: int, body: str, *, location: str = "") -> None:
        """零界面降级：只返回纯文本引导，绝不渲染内置首页。"""
        raw = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        if location:
            self.send_header("Location", location)
        self.end_headers()
        self.wfile.write(raw)

    def _root(self, cfg: Settings, raw_path: str, had_prefix: bool) -> None:
        """v0.6 根路径：role=shell 微应用未装/已停/异常均给 CLI 引导，不白屏。"""
        manager = lifecycle.LifecycleManager(cfg)
        shell = manager.find_by_role("shell")
        prefix = cfg.gateway_prefix.rstrip("/")
        if shell is None:
            self._text(200, (
                "fnPanel 内核已就绪（零界面模式）。\n"
                "尚未安装主页面微应用，请执行：\n"
                "  fnpanel microapp add <主页面包> --id shell --role shell\n"
                "  fnpanel microapp start shell\n"
                "安装后刷新本页即可跳转。\n"
            ))
            return
        if not shell["installed"]:
            self._text(200, "请先安装主页面微应用：fnpanel microapp add <主页面包> --id shell --role shell\n")
            return
        if not shell["enabled"] or shell["runtime"] != "running":
            self._text(410, (
                f"主页面微应用（{shell['id']}）已关闭或停止。\n"
                f"  fnpanel microapp start {shell['id']}\n"
            ))
            return
        if shell["health"] == "failed":
            self._text(503, (
                f"主页面微应用（{shell['id']}）健康检查失败。\n"
                f"  fnpanel microapp status {shell['id']}\n"
            ))
            return
        # 已安装且健康：302 跳转到 shell 微应用资源（由网关/静态层提供）
        entry = shell["package_path"] or "shell"
        slug = entry.strip("/") or "shell"
        target = f"{prefix}/{slug}/" if had_prefix else f"/{slug}/"
        self._text(302, "正在跳转主页面微应用…", location=target)

    @staticmethod
    def _match_microapp(path: str) -> tuple[str, str] | None:
        """匹配微应用代理路径，返回 (app_id, 上游资源路径)。

        - /api/containers...            -> docker 兼容别名
        - /api/microapp/{id}/{res}...   -> 通用形式，{res} 为上游资源前缀
        """
        if path.startswith("/api/containers"):
            # 兼容别名：/api/containers/x  ->  上游 /containers/x
            return "docker", f"/containers{path[len('/api/containers'):]}"
        parts = path.strip("/").split("/")
        # ["api", "microapp", id, resource, ...] —— id 之后的路径原样透传给上游
        if len(parts) >= 4 and parts[0] == "api" and parts[1] == "microapp" and parts[2] in MICROAPPS:
            app_id = parts[2]
            return app_id, "/" + "/".join(parts[3:])
        return None

    def _proxy_microapp(self, app_id: str, upstream_path: str, method: str) -> None:
        """把请求转发到独立微应用进程；微应用未启动时返回空态，不让主界面崩。"""
        import os
        import urllib.error
        import urllib.request

        spec = MICROAPPS[app_id]
        upstream = os.environ.get(str(spec["env"]), f"http://127.0.0.1:{spec['port']}")
        target = f"{upstream.rstrip('/')}{upstream_path}"
        empty_key = str(spec["prefix"])
        try:
            req = urllib.request.Request(target, method=method)
            if method == "POST":
                req.add_header("Content-Type", "application/json")
                req.data = self._body_bytes()
            with urllib.request.urlopen(req, timeout=6) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
            self._json(200, payload)
        except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError):
            # 微应用未运行：返回结构一致的空态，前端可安全渲染
            self._json(200, {empty_key: [], "source": "unavailable", "reason": "微应用未运行"})

    def _body_bytes(self) -> bytes:
        length = int(self.headers.get("Content-Length", "0") or "0")
        raw = self.rfile.read(length) if length > 0 else b"{}"
        return raw or b"{}"

    def _body(self) -> dict:
        length = int(self.headers.get("Content-Length", "0") or "0")
        if length <= 0:
            return {}
        try:
            raw = self.rfile.read(length).decode("utf-8")
            return json.loads(raw) if raw else {}
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise auth.AuthError(HTTPStatus.BAD_REQUEST, "请求体不是合法 JSON")

    def _csrf(self, user: auth.User) -> None:
        token = self.headers.get("X-CSRF-Token", "")
        expected = auth.issue_session(_s(settings), user.uid, user.role, user.auth_source)
        if token and token != expected:
            raise auth.AuthError(HTTPStatus.FORBIDDEN, "CSRF 校验失败")

    def _static(self, rel: str, base: str = "/") -> None:
        root = _s(settings).static_dir.resolve()
        # 微应用静态资源位于 app/www/microapps/ 下，仍在同一静态根内
        target = (root / rel.lstrip("/")).resolve()
        # is_relative_to 跨平台安全（Windows 分隔符为 \，字符串前缀判断会误判）
        if not target.is_relative_to(root):
            self._json(404, {"error": "资源不存在"})
            return
        if target.is_dir():
            target = target / "index.html"
        if not target.exists() or not target.is_file():
            self._json(404, {"error": "资源不存在"})
            return
        mime = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
        if mime.startswith("text/") or mime in {"application/javascript", "application/json"}:
            mime += "; charset=utf-8"
        data = target.read_bytes()
        # 仅主页面注入 base；微应用 iframe 有独立文档，注入会破坏其相对资源路径
        if target.name == "index.html" and target.parent == root:
            text = data.decode("utf-8")
            if "<base " not in text:
                tag = f'<base href="{base}">'
                text = text.replace("<head>", f"<head>\n{tag}", 1)
                data = text.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-cache" if target.suffix == ".html" else "public, max-age=3600")
        self.end_headers()
        self.wfile.write(data)

    # ---------- routes ----------
    def do_GET(self) -> None:  # noqa: N802 - stdlib API
        self._dispatch("GET")

    def do_POST(self) -> None:  # noqa: N802
        self._dispatch("POST")

    def _dispatch(self, method: str) -> None:
        global _tick
        cfg = _s(settings)
        parsed = urlsplit(self.path)
        raw_path = parsed.path
        # fnOS 统一网关把 /app/fnpanel/... 整段路径转发进来，需剥离前缀再路由。
        # 本地开发无前缀时 prefix 不匹配，行为不变。
        prefix = cfg.gateway_prefix.rstrip("/")
        path = raw_path
        had_prefix = bool(prefix and (path == prefix or path.startswith(prefix + "/")))
        if had_prefix:
            path = path[len(prefix):] or "/"
        query = parse_qs(parsed.query)
        try:
            if path.startswith("/api/"):
                self._api(method, path, query, cfg)
            elif method == "GET":
                if path in {"/", ""}:
                    # v0.6：根路径不再返回自带首页，只做微应用发现与降级引导
                    self._root(cfg, raw_path, had_prefix)
                else:
                    base = (prefix + "/") if had_prefix else "/"
                    # shell 微应用资源入口：/shell/ -> 主页面静态资源
                    if path in {"/shell", "/shell/"}:
                        self._static("index.html", base=base)
                    else:
                        self._static(path, base=base)
            else:
                self._json(HTTPStatus.METHOD_NOT_ALLOWED, {"error": "不支持的方法"})
        except auth.AuthError as exc:
            self._error(exc)
        except Exception as exc:  # noqa: BLE001 - 顶层兜底，记录后返回 500
            import traceback
            traceback.print_exc()
            self._json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": "服务内部错误"})

    def _api(self, method: str, path: str, query: dict, cfg: Settings) -> None:
        global _tick
        # 公开端点：无需身份
        if path == "/api/health" and method == "GET":
            self._json(200, {"ok": True, "version": __version__, "dev": cfg.dev_mode})
            return

        # 公开端点：面板自有账号登录（仅非网关入口使用，网关入口一律走 X-Trim-*）
        if path == "/api/auth/login" and method == "POST":
            body = self._body()
            user = auth.login_local(cfg, str(body.get("username", "")), str(body.get("password", "")))
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Set-Cookie", (
                f"{auth.SESSION_COOKIE}={user.session_token}; Path=/; HttpOnly; SameSite=Lax"
            ))
            payload = json.dumps({
                "ok": True, "role": user.role, "auth_source": user.auth_source,
                "csrf": user.session_token,
            }, ensure_ascii=False).encode("utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(payload)
            return

        if path == "/api/auth/logout" and method == "POST":
            self.send_response(200)
            self.send_header("Set-Cookie", (
                f"{auth.SESSION_COOKIE}=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax"
            ))
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"{}")
            return

        user = auth.resolve_user(cfg, self)

        if path == "/api/session" and method == "GET":
            self._json(200, {
                "user": {
                    "uid": user.fnos_userid, "name": user.display_name,
                    "role": user.role, "is_admin": user.is_admin,
                    "auth_source": user.auth_source, "local_role": user.local_role,
                    "csrf": user.session_token, "dev_mode": cfg.dev_mode,
                },
                "permissions": rbac.matrix(cfg),
                "host": runtime_info(),
            })
            return

        if path == "/api/metrics" and method == "GET":
            auth.require(cfg, user, "overview.read")
            with _tick_lock:
                _tick += 1
                current = _tick
            data = collectors.collect(cfg, current)
            db.purge_old(cfg)
            stream.broadcast("metrics", data)
            self._json(200, data)
            return

        if path == "/api/metrics/history" and method == "GET":
            auth.require(cfg, user, "overview.read")
            rows = db.get_conn(cfg).execute(
                "SELECT ts, cpu, mem, disk FROM metric_sample ORDER BY id DESC LIMIT 120"
            ).fetchall()
            self._json(200, {"samples": [dict(r) for r in reversed(rows)]})
            return

        if path == "/api/services" and method == "GET":
            auth.require(cfg, user, "overview.read")
            self._json(200, services.list_services(cfg))
            return

        if path.startswith("/api/services/") and method == "POST":
            auth.require(cfg, user, "service.control")
            self._csrf(user)
            parts = path.split("/")
            name, action = parts[3], parts[4] if len(parts) > 4 else ""
            self._json(200, services.service_action(cfg, name, action, user))
            return

        if path == "/api/logs" and method == "GET":
            auth.require(cfg, user, "log.read")
            self._json(200, logs.query_logs(
                cfg,
                query.get("q", [""])[0],
                query.get("level", ["ALL"])[0],
                int(query.get("limit", ["200"])[0]),
            ))
            return

        if path == "/api/plugins" and method == "GET":
            auth.require(cfg, user, "overview.read")
            self._json(200, plugins.list_plugins(cfg))
            return

        if path.startswith("/api/plugins/") and method == "POST":
            self._csrf(user)
            parts = path.split("/")
            plugin_id, action = parts[3], parts[4] if len(parts) > 4 else ""
            body = self._body()
            if action == "toggle":
                auth.require(cfg, user, "plugin.toggle")
                self._json(200, plugins.toggle_plugin(cfg, plugin_id, bool(body.get("enabled")), user))
            elif action == "install":
                auth.require(
                    cfg, user,
                    "plugin.install_thirdparty" if body.get("source") == "unverified" else "plugin.install_official",
                )
                self._json(200, plugins.install_plugin(cfg, plugin_id, user, body.get("capabilities", [])))
            elif action == "uninstall":
                auth.require(cfg, user, "plugin.install_official")
                self._json(200, plugins.uninstall_plugin(cfg, plugin_id, user))
            else:
                self._json(404, {"error": "未知插件操作"})
            return

        if path == "/api/users" and method == "GET":
            auth.require(cfg, user, "overview.read")
            self._json(200, {"users": auth.list_users(cfg), "admin_count": auth.count_admins(cfg)})
            return

        if path.startswith("/api/users/") and method == "POST":
            auth.require(cfg, user, "user.manage")
            self._csrf(user)
            parts = path.split("/")
            target_uid, action = parts[3], parts[4] if len(parts) > 4 else ""
            if action == "role":
                auth.assign_role(cfg, target_uid, self._body().get("role", ""), user)
            elif action == "toggle":
                auth.toggle_user(cfg, target_uid, user)
            else:
                self._json(404, {"error": "未知用户操作"})
                return
            self._json(200, {"ok": True})
            return

        if path == "/api/permissions/matrix" and method == "GET":
            auth.require(cfg, user, "overview.read")
            self._json(200, rbac.matrix(cfg))
            return

        if path == "/api/audit" and method == "GET":
            auth.require(cfg, user, "audit.read")
            self._json(200, {"entries": audit.query(cfg, int(query.get("limit", ["100"])[0]))})
            return

        if path == "/api/audit/simulate-denied" and method == "POST":
            self._csrf(user)
            from .audit import record as rec
            rec(cfg, user.fnos_userid, "access_denied", "simulated", "denied", user.display_name,
                "模拟越权请求，用于验证 403 文案与审计")
            self._json(403, {"error": "403 · 当前角色无此权限，已写入 access_denied 审计", "code": 403})
            return

        if path == "/api/settings" and method == "GET":
            auth.require(cfg, user, "overview.read")
            rows = db.get_conn(cfg).execute("SELECT key, value FROM settings").fetchall()
            self._json(200, {"settings": {r["key"]: r["value"] for r in rows}})
            return

        if path == "/api/settings" and method == "POST":
            auth.require(cfg, user, "settings.write")
            self._csrf(user)
            body = self._body()
            with db.write_tx(cfg) as conn:
                for key, value in body.items():
                    if not isinstance(key, str) or len(key) > 60 or not isinstance(value, str):
                        raise auth.AuthError(HTTPStatus.BAD_REQUEST, "设置项必须是短键名与字符串值")
                    conn.execute(
                        "INSERT INTO settings(key, value) VALUES (?,?) "
                        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                        (key, value),
                    )
            audit.record(cfg, user.fnos_userid, "settings.write", ",".join(body), "success", user.display_name)
            self._json(200, {"ok": True})
            return

        # ---------- 批次 3：自有账号与双轨冲突 ----------
        if path == "/api/local-accounts" and method == "GET":
            auth.require(cfg, user, "user.manage")
            self._json(200, {"accounts": auth.list_users(cfg)})
            return

        if path == "/api/local-accounts" and method == "POST":
            auth.require(cfg, user, "user.manage", write=True)
            self._csrf(user)
            body = self._body()
            self._json(200, auth.create_local_account(
                cfg, str(body.get("username", "")), str(body.get("password", "")),
                str(body.get("role", "viewer")), str(body.get("display_name", "")), user,
            ))
            return

        if path == "/api/audit/simulate-conflict" and method == "POST":
            self._csrf(user)
            local = user.local_role or "operator"
            applied = rbac.lower_role(user.role, local)
            audit.record(
                cfg, user.fnos_userid, "auth_conflict", user.fnos_userid, "success",
                user.display_name, f"gateway={user.role} / local={local} -> 应用 {applied}",
                auth_source=user.auth_source,
            )
            self._json(200, {"applied_role": applied, "local_role": local, "gateway_role": user.role})
            return

        # ---------- 批次 2：文件管理 ----------
        if path == "/api/files" and method == "GET":
            auth.require(cfg, user, "file.manage")
            self._json(200, files.list_dir(cfg, query.get("path", ["/"])[0], user))
            return

        if path == "/api/files/read" and method == "GET":
            auth.require(cfg, user, "file.manage")
            self._json(200, files.read_file(
                cfg, query.get("path", [""])[0], user,
                int(query.get("offset", ["0"])[0]),
                int(query.get("limit", [str(files.CHUNK_SIZE)])[0]),
            ))
            return

        if path in {"/api/files/write", "/api/files/delete"} and method == "POST":
            auth.require(cfg, user, "file.manage", write=True)
            self._csrf(user)
            import base64
            body = self._body()
            target = str(body.get("path", ""))
            if path.endswith("write"):
                try:
                    data = base64.b64decode(str(body.get("data", "")), validate=True)
                except (ValueError, TypeError):
                    raise auth.AuthError(HTTPStatus.BAD_REQUEST, "data 必须是合法 base64") from None
                self._json(200, files.write_file(cfg, target, data, user, bool(body.get("append"))))
            else:
                self._json(200, files.delete_path(cfg, target, user))
            return

        # ---------- 批次 2：备份 / 快照 ----------
        if path == "/api/backups" and method == "GET":
            auth.require(cfg, user, "file.manage")
            self._json(200, backup.list_tasks(cfg))
            return

        if path == "/api/backups" and method == "POST":
            auth.require(cfg, user, "file.manage", write=True)
            self._csrf(user)
            self._json(200, backup.create_task(cfg, self._body(), user))
            return

        if path.startswith("/api/backups/"):
            auth.require(cfg, user, "file.manage", write=True)
            self._csrf(user)
            parts = path.split("/")
            try:
                task_id = int(parts[3])
            except (IndexError, ValueError):
                raise auth.AuthError(HTTPStatus.BAD_REQUEST, "非法任务 ID") from None
            action = parts[4] if len(parts) > 4 else ""
            if action == "toggle":
                self._json(200, backup.toggle_task(cfg, task_id, bool(self._body().get("enabled")), user))
            elif action == "run":
                self._json(200, backup.run_task(cfg, task_id, user))
            else:
                self._json(404, {"error": "未知备份操作"})
            return

        # ---------- 批次 1：自研插件导入（强制签名） ----------
        if path == "/api/plugins/import" and method == "POST":
            auth.require(cfg, user, "plugin.install_thirdparty")
            self._csrf(user)
            body = self._body()
            manifest = body.get("manifest")
            if not isinstance(manifest, dict):
                raise auth.AuthError(HTTPStatus.BAD_REQUEST, "manifest 必须是对象")
            self._json(200, plugins.install_fplugin(
                cfg, manifest, str(body.get("signature", "")), user,
            ))
            return

        # ---------- 批次 4：平台化 ----------
        if path == "/api/proxy/sites" and method == "GET":
            auth.require(cfg, user, "overview.read")
            self._json(200, platform.list_sites(cfg))
            return

        if path == "/api/proxy/sites" and method == "POST":
            auth.require(cfg, user, "settings.write", write=True)
            self._csrf(user)
            self._json(200, platform.add_site(cfg, self._body(), user))
            return

        if path.startswith("/api/proxy/sites/") and path.endswith("/renew") and method == "POST":
            auth.require(cfg, user, "settings.write", write=True)
            self._csrf(user)
            parts = path.split("/")
            self._json(200, platform.renew_cert(cfg, int(parts[4]), user))
            return

        if path == "/api/hosts" and method == "GET":
            auth.require(cfg, user, "overview.read")
            self._json(200, platform.list_hosts(cfg))
            return

        if path == "/api/hosts" and method == "POST":
            auth.require(cfg, user, "settings.write", write=True)
            self._csrf(user)
            self._json(200, platform.create_host(cfg, self._body(), user))
            return

        if path.startswith("/api/hosts/") and path.endswith("/revoke") and method == "POST":
            auth.require(cfg, user, "settings.write", write=True)
            self._csrf(user)
            self._json(200, platform.revoke_host(cfg, int(path.split("/")[3]), user))
            return

        if path == "/api/license" and method == "GET":
            auth.require(cfg, user, "overview.read")
            self._json(200, platform.license_status(cfg))
            return

        if path == "/api/license" and method == "POST":
            auth.require(cfg, user, "settings.write", write=True)
            self._csrf(user)
            self._json(200, platform.activate_license(cfg, str(self._body().get("code", "")), user))
            return

        if path == "/api/linux" and method == "GET":
            auth.require(cfg, user, "overview.read")
            self._json(200, platform.linux_info(cfg))
            return

        # ---------- 批次 5：系统账号管理（默认关闭） ----------
        if path == "/api/sysaccount" and method == "GET":
            auth.require(cfg, user, "overview.read")
            self._json(200, {"enabled": platform.sysaccount_enabled(),
                             "whitelist": sorted(platform.SYSACCOUNT_ALLOWED),
                             "retention_days": 180})
            return

        if path == "/api/sysaccount" and method == "POST":
            auth.require(cfg, user, "system.account", write=True)
            self._csrf(user)
            self._json(200, platform.system_account_op(cfg, self._body(), user))
            return

        # ---------- v0.6 生命周期 API：Web 商店与 CLI 共用 LifecycleManager ----------
        if path in {"/api/microapps", "/api/microapp/lifecycle"} and method == "GET":
            auth.require(cfg, user, "overview.read")
            manager = lifecycle.LifecycleManager(cfg)
            self._json(200, {"apps": manager.list(include_removed="all" in query)})
            return

        if path.startswith("/api/microapp/lifecycle/") and method == "POST":
            parts = path.split("/")
            # /api/microapp/lifecycle/{action}[/{id}]
            action = parts[4] if len(parts) > 4 else ""
            app_id = parts[5] if len(parts) > 5 else ""
            body = self._body()
            self._csrf(user)
            actor = lifecycle.Actor.from_user(user)
            manager = lifecycle.LifecycleManager(cfg)
            perm = {
                "start": "plugin.toggle", "stop": "plugin.stop",
                "disable": "plugin.toggle", "delete": "plugin.delete",
                "add": "plugin.install_official", "health": "plugin.toggle",
            }.get(action)
            if perm is None:
                self._json(404, {"error": "未知生命周期动作"})
                return
            if action == "add" and body.get("source") == "unverified":
                perm = "plugin.install_thirdparty"
            auth.require(cfg, user, perm, write=True)
            app_id = app_id or str(body.get("id", ""))
            try:
                if action == "add":
                    result = manager.add(
                        app_id, str(body.get("package", "")), actor=actor,
                        signature=str(body.get("signature", "")),
                        capabilities=body.get("capabilities"),
                        role=str(body.get("role", "feature")),
                        confirmed=bool(body.get("confirmed")),
                    )
                elif action == "health":
                    result = manager.health_check(app_id, actor=actor)
                else:
                    kwargs = {"actor": actor}
                    if action == "delete":
                        kwargs["yes"] = bool(body.get("yes"))
                    result = getattr(manager, action)(app_id, **kwargs)
                self._json(200, result)
            except auth.AuthError as exc:
                self._json(exc.status, {"error": exc.message, "code": exc.status})
            return

        if path.startswith("/api/microapp/lifecycle/") and method == "GET":
            parts = path.split("/")
            if len(parts) >= 5 and parts[4] == "status":
                auth.require(cfg, user, "overview.read")
                self._json(200, lifecycle.LifecycleManager(cfg).status(parts[5]))
                return

        # P2 微应用通用代理：/api/microapp/{id}/{resource}/... 与兼容别名 /api/containers...
        micro = self._match_microapp(path)
        if micro and method in {"GET", "POST"}:
            app_id, suffix = micro
            spec = MICROAPPS[app_id]
            auth.require(cfg, user, str(spec["write"] if method == "POST" else spec["read"]))
            self._proxy_microapp(app_id, suffix, method)
            return

        if path == "/api/stream" and method == "GET":
            auth.require(cfg, user, "overview.read")
            q = stream.subscribe()
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "keep-alive")
            self.end_headers()
            try:
                for chunk in stream.stream(q):
                    self.wfile.write(chunk)
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
                pass
            return

        self._json(404, {"error": "接口不存在"})


class UnixHandler(Handler):
    """统一网关转发到 Unix Socket，客户端地址为空时按可信网关处理。"""

    def address_string(self) -> str:
        return "gateway"


class TCPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


if UnixStreamServer is not None:  # pragma: no cover - Linux 网关路径
    class UnixServer(UnixStreamServer):
        daemon_threads = True

        def __init__(self, path: str, handler) -> None:
            if Path(path).exists():
                Path(path).unlink()
            super().__init__(path, handler)
else:
    UnixServer = None  # type: ignore[assignment,misc]


def serve(cfg: Settings) -> None:
    global settings
    settings = cfg
    db.bootstrap(cfg)
    rbac.ensure_rules(cfg)
    db.purge_old(cfg)
    # v0.6：启动时以安装态为准修复不一致组合并写 state_inconsistent 审计
    lifecycle.LifecycleManager(cfg).reconcile(actor=lifecycle.Actor("system", "system", "cli"))

    if cfg.socket_path and UnixServer is not None:

        cfg.socket_path.parent.mkdir(parents=True, exist_ok=True)
        server = UnixServer(str(cfg.socket_path), UnixHandler)
        print(f"fnPanel 监听 Unix Socket: {cfg.socket_path}")
    elif cfg.socket_path:
        raise RuntimeError("当前平台不支持 Unix Socket，请使用 TCP 端口模式")
    else:
        server = TCPServer((cfg.host, cfg.port), Handler)
        print(f"fnPanel 开发服务: http://{cfg.host}:{cfg.port}  (mock={cfg.mock_data})")
    try:
        server.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        db.close_conn()
